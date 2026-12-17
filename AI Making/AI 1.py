#!/usr/bin/env python3
"""
V15 - Thin Cognitive Core
Transformer is optional and strictly a rephraser.
Intent classification is rule-based. All reasoning is symbolic.
"""
import os

os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"

import torch
import faiss
import numpy as np
import sympy as sp
import requests
import time
import re
import random
import logging
from datetime import datetime, timedelta
from sentence_transformers import SentenceTransformer
from transformers import AutoModelForCausalLM, AutoTokenizer
from collections import defaultdict
from typing import List, Dict, Tuple, Optional
import nltk
from nltk.tokenize import word_tokenize
from nltk.tag import pos_tag

try:
    nltk.data.find('tokenizers/punkt')
except LookupError:
    nltk.download('punkt')
    nltk.download('averaged_perceptron_tagger_eng')
    nltk.download('punkt_tab')

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


# ------------------------------------------------------------------
# 0. GROUNDING ENGINE (unchanged)
# ------------------------------------------------------------------
class GroundingEngine:
    @staticmethod
    def _wikipedia(query: str) -> Tuple[Optional[str], str, float]:
        try:
            search_url = "https://en.wikipedia.org/w/api.php"
            params = {"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": 1}
            resp = requests.get(search_url, params=params, timeout=3)
            if resp.status_code != 200:
                return None, "", 0.0
            data = resp.json()
            pages = data.get("query", {}).get("search", [])
            if not pages:
                return None, "", 0.0
            title = pages[0]["title"]
            summary_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{title.replace(' ', '_')}"
            resp = requests.get(summary_url, timeout=3)
            if resp.status_code != 200:
                return None, "", 0.0
            data = resp.json()
            return data.get("extract"), "wikipedia", 0.92
        except Exception:
            return None, "", 0.0

    @staticmethod
    def _duckduckgo(query: str) -> Tuple[Optional[str], str, float]:
        try:
            url = "https://api.duckduckgo.com/"
            params = {"q": query, "format": "json", "no_html": 1, "skip_disambig": 1}
            resp = requests.get(url, params=params, timeout=2)
            if resp.status_code != 200:
                return None, "", 0.0
            data = resp.json()
            if data.get("Abstract"):
                return data["Abstract"], "duckduckgo", 0.78
            if data.get("Definition"):
                return data["Definition"], "duckduckgo", 0.65
            return None, "", 0.0
        except Exception:
            return None, "", 0.0

    @staticmethod
    def _math_verify(claim: str) -> Tuple[Optional[str], str, float]:
        cleaned = re.sub(r'[?.,!]', '', claim).strip()
        if re.match(r'^[\d+\-*/()\s]+$', cleaned):
            try:
                result = float(sp.sympify(cleaned))
                return f"{cleaned} = {result}", "math_sympy", 0.99
            except (ValueError, TypeError, sp.SympifyError):
                pass
        return None, "", 0.0

    @staticmethod
    def verify(claim: str) -> Tuple[Optional[str], str, float]:
        for method in (GroundingEngine._math_verify,
                       GroundingEngine._wikipedia,
                       GroundingEngine._duckduckgo):
            res, src, conf = method(claim)
            if res:
                return res, src, conf
        return None, "", 0.0


# ------------------------------------------------------------------
# 1. CALIBRATION TRACKER
# ------------------------------------------------------------------
class CalibrationTracker:
    def __init__(self):
        self.source_priors = {
            'wikipedia': 0.85, 'duckduckgo': 0.70, 'math_sympy': 0.99,
            'seed': 0.90, 'user': 0.50, 'llm_rephrased': 0.60, 'inferred': 0.70
        }
        self.history = {src: [] for src in self.source_priors}

    def update(self, source: str, predicted_conf: float, was_correct: bool):
        self.history[source].append((predicted_conf, 1.0 if was_correct else 0.0))
        if len(self.history[source]) > 100:
            self.history[source].pop(0)
        if len(self.history[source]) > 5:
            brier = float(np.mean([(p - a) ** 2 for p, a in self.history[source]]))
            correction = 1.0 - min(1.0, brier * 2)
            self.source_priors[source] = max(0.1, min(0.99, self.source_priors[source] * 0.7 + correction * 0.3))

    def calibrate(self, source: str, raw_conf: float) -> float:
        prior = self.source_priors.get(source, 0.5)
        return (raw_conf * 0.6) + (prior * 0.4)


# ------------------------------------------------------------------
# 2. ADAPTIVE LEARNER
# ------------------------------------------------------------------
class AdaptiveLearner:
    def __init__(self):
        self.curiosity_threshold = 0.3
        self.curiosity_history = []
        self.rule_confidence_base = 0.85
        self.rule_performance = []
        self.interaction_log = []

    def update_curiosity(self, was_helpful: bool):
        self.curiosity_history.append(was_helpful)
        if len(self.curiosity_history) > 50:
            self.curiosity_history.pop(0)
        helpful_rate = sum(self.curiosity_history) / len(self.curiosity_history) if self.curiosity_history else 0.5
        if helpful_rate > 0.6:
            self.curiosity_threshold = max(0.1, self.curiosity_threshold - 0.02)
        elif helpful_rate < 0.4:
            self.curiosity_threshold = min(0.8, self.curiosity_threshold + 0.02)
        logger.info(
            f"Curiosity threshold adjusted to {self.curiosity_threshold:.2f} (helpful rate: {helpful_rate:.2f})")

    def update_rule_confidence(self, was_correct: bool):
        self.rule_performance.append(was_correct)
        if len(self.rule_performance) > 30:
            self.rule_performance.pop(0)
        correct_rate = sum(self.rule_performance) / len(self.rule_performance) if self.rule_performance else 0.5
        self.rule_confidence_base = max(0.5, min(0.95, self.rule_confidence_base * 0.8 + correct_rate * 0.2))
        logger.info(f"Inference rule confidence base adjusted to {self.rule_confidence_base:.2f}")

    def learn_from_correction(self, query: str, correct_fact: str, belief_graph: 'TemporalBeliefGraph',
                              memory: 'MemorySystem'):
        subject = TemporalBeliefGraph.extract_subject(query)
        belief_graph.add_fact(subject, "is", correct_fact, 0.98, "user_correction")
        memory.store(correct_fact, "user_correction", 0.98, grounded=True)
        self.interaction_log.append(("correction", query, correct_fact, time.time()))
        logger.info(f"Learned correction: '{query}' → '{correct_fact}'")

    def get_curiosity_threshold(self) -> float:
        return self.curiosity_threshold

    def get_rule_confidence(self) -> float:
        return self.rule_confidence_base


# ------------------------------------------------------------------
# 3. TEMPORAL BELIEF GRAPH
# ------------------------------------------------------------------
class TemporalBeliefGraph:
    def __init__(self):
        self.graph = defaultdict(lambda: defaultdict(list))

    @staticmethod
    def extract_subject(query: str) -> str:
        tokens = word_tokenize(query)
        tagged = pos_tag(tokens)
        for word, tag in tagged:
            if tag in ('NNP', 'NN', 'NNS', 'NNPS'):
                return word
        stopwords = {'what', 'which', 'who', 'where', 'when', 'why', 'how', 'is', 'are', 'the', 'a', 'an', 'do', 'does'}
        for word in tokens:
            if word.lower() not in stopwords:
                return word
        return tokens[0] if tokens else "unknown"

    def add_fact(self, subject: str, predicate: str, obj: str, confidence: float, source: str,
                 validity_days: int = 3650):
        now = datetime.now()
        entry = {"object": obj, "confidence": confidence, "source": source, "start": now,
                 "end": now + timedelta(days=validity_days), "sources": {source}}
        for existing in self.graph[subject][predicate]:
            if existing["object"] == obj:
                existing["sources"].add(source)
                existing["confidence"] = max(existing["confidence"], confidence)
                if existing["end"] < now + timedelta(days=30):
                    existing["end"] = now + timedelta(days=validity_days)
                return
        self.graph[subject][predicate].append(entry)

    def query(self, subject: str, predicate: str) -> List[Dict]:
        now = datetime.now()
        results = [e for e in self.graph[subject][predicate] if e["start"] <= now <= e["end"]]
        results.sort(key=lambda x: (x["confidence"], len(x["sources"])), reverse=True)
        return results

    def get_all_facts(self) -> List[Tuple[str, str, str, float]]:
        now = datetime.now()
        facts = []
        for subj, preds in self.graph.items():
            for pred, entries in preds.items():
                for e in entries:
                    if e["start"] <= now <= e["end"]:
                        facts.append((subj, pred, e["object"], e["confidence"]))
        return facts


# ------------------------------------------------------------------
# 4. INFERENCE ENGINE
# ------------------------------------------------------------------
class InferenceEngine:
    def __init__(self, belief_graph: TemporalBeliefGraph, adaptive_learner: AdaptiveLearner):
        self.belief = belief_graph
        self.learner = adaptive_learner
        self.transitive_predicates = {
            'older_than': 'older_than', 'younger_than': 'younger_than',
            'taller_than': 'taller_than', 'shorter_than': 'shorter_than',
            'greater_than': 'greater_than', 'less_than': 'less_than',
        }

    @staticmethod
    def _derive_grandparent(facts: List[Tuple[str, str, str, float]], rule_confidence: float
                            ) -> List[Tuple[str, str, str, float]]:
        parent_map = defaultdict(list)
        for subj, pred, obj, conf in facts:
            if pred == 'parent_of':
                parent_map[obj].append((subj, conf))
        new_facts = []
        for subj, pred, obj, conf in facts:
            if pred == 'parent_of':
                for grandparent, conf2 in parent_map.get(obj, []):
                    new_conf = conf * conf2 * rule_confidence
                    new_facts.append((grandparent, 'grandparent_of', obj, new_conf))
        return new_facts

    def _apply_transitive_closure(self, facts: List[Tuple[str, str, str, float]]) -> List[Tuple[str, str, str, float]]:
        new_facts = []
        for pred, _ in self.transitive_predicates.items():
            chain = defaultdict(list)
            for subj, p, obj, conf in facts:
                if p == pred:
                    chain[obj].append((subj, conf))
            for subj, p, obj, conf in facts:
                if p == pred:
                    for subj2, conf2 in chain.get(obj, []):
                        new_conf = conf * conf2 * self.learner.get_rule_confidence()
                        new_facts.append((subj2, pred, subj, new_conf))
        return new_facts

    def _apply_family_rules(self, facts: List[Tuple[str, str, str, float]]) -> List[Tuple[str, str, str, float]]:
        return self._derive_grandparent(facts, self.learner.get_rule_confidence())

    def reason(self) -> List[Tuple[str, str, str, float]]:
        facts = self.belief.get_all_facts()
        new_facts = []
        max_iterations = 5
        for _ in range(max_iterations):
            transitive = self._apply_transitive_closure(facts)
            family = self._apply_family_rules(facts)
            combined = transitive + family
            added_any = False
            for s, p, o, c in combined:
                if c > 0.3:
                    self.belief.add_fact(s, p, o, c, "inferred")
                    new_facts.append((s, p, o, c))
                    added_any = True
            facts = self.belief.get_all_facts()
            if not added_any:
                break
        return new_facts

    def answer_query(self, query: str) -> Optional[str]:
        if 'oldest' in query.lower():
            older_facts = [(s, o, c) for s, p, o, c in self.belief.get_all_facts() if p == 'older_than']
            if older_facts:
                graph = {}
                for s, o, _ in older_facts:
                    graph.setdefault(s, []).append(o)
                all_people = {s for s, _, _ in older_facts} | {o for _, o, _ in older_facts}
                oldest_candidates = all_people - {o for _, o, _ in older_facts}
                if oldest_candidates:
                    return f"The oldest among them is {next(iter(oldest_candidates))}."
        return None


# ------------------------------------------------------------------
# 5. CURIOSITY ENGINE
# ------------------------------------------------------------------
class CuriosityEngine:
    @staticmethod
    def entropy(probs: List[float]) -> float:
        probs = np.array(probs) / (np.sum(probs) + 1e-8)
        return -np.sum(probs * np.log(probs + 1e-8))

    @staticmethod
    def should_explore(memory_system, query: str, threshold: float) -> bool:
        current = memory_system.retrieve(query, k=5)
        if not current:
            return True
        current_sims = [float(m['similarity']) for m in current]
        simulated = current_sims + [0.95]
        ig = max(0.0, CuriosityEngine.entropy(current_sims) - CuriosityEngine.entropy(simulated))
        logger.info(f"InfoGain: {ig:.4f}, Threshold: {threshold:.2f}")
        return ig > threshold


# ------------------------------------------------------------------
# 6. MEMORY SYSTEM
# ------------------------------------------------------------------
class MemorySystem:
    def __init__(self, embed_model='all-MiniLM-L6-v2', dim=384):
        self.embedder = SentenceTransformer(embed_model)
        self.dim = dim
        self.index = faiss.IndexFlatIP(dim)
        self.metadata: List[dict] = []
        self.id_counter = 0

    def _embed(self, text: str) -> np.ndarray:
        emb = self.embedder.encode(text, convert_to_numpy=True)
        emb = emb / (np.linalg.norm(emb) + 1e-8)
        return emb.reshape(1, -1).astype(np.float32)

    def store(self, text: str, source: str, confidence: float, grounded: bool = False) -> int:
        if confidence < 0.2:
            return -1
        if self.metadata:
            emb = self._embed(text)
            scores, _ = self.index.search(emb, 1)
            if scores[0][0].item() > 0.95:
                return -1
        emb = self._embed(text)
        self.index.add(emb)
        entry = {'id': self.id_counter, 'text': text, 'confidence': float(confidence),
                 'grounded': grounded, 'source': source, 'timestamp': time.time(), 'index_pos': len(self.metadata)}
        self.metadata.append(entry)
        self.id_counter += 1
        return entry['id']

    def retrieve(self, query: str, k: int = 3, min_conf: float = 0.0, require_grounded: bool = False) -> List[dict]:
        emb = self._embed(query)
        scores, indices = self.index.search(emb, k)
        results = []
        for score, idx in zip(scores[0], indices[0]):
            idx = int(idx)
            if idx < len(self.metadata):
                mem = self.metadata[idx]
                if mem['confidence'] >= min_conf and (not require_grounded or mem['grounded']):
                    results.append({**mem, 'similarity': float(score.item())})
        return results

    def archive(self, threshold_days=30):
        keep = [m for m in self.metadata if not (m['confidence'] < 0.3 and not m['grounded'] and (
                    time.time() - m['timestamp']) > threshold_days * 86400)]
        if len(keep) < len(self.metadata):
            self.metadata = keep
            if not self.metadata:
                self.index = faiss.IndexFlatIP(self.dim)
                return
            texts = [m['text'] for m in self.metadata]
            embs = self.embedder.encode(texts, convert_to_numpy=True)
            embs = embs / (np.linalg.norm(embs, axis=1, keepdims=True) + 1e-8)
            self.index = faiss.IndexFlatIP(self.dim)
            self.index.add(embs.astype(np.float32))


# ------------------------------------------------------------------
# 7. INTENT CLASSIFIER (Rule-based, No LLM)
# ------------------------------------------------------------------
class IntentClassifier:
    @staticmethod
    def classify(query: str) -> Dict[str, str]:
        lower = query.lower().strip()
        # Greeting
        if re.match(r'^(hi|hello|hey|greetings|howdy|sup|yo|what\'s up)', lower):
            return {'intent': 'greeting', 'subject': ''}
        # Correction
        if lower.startswith('correction:'):
            return {'intent': 'correction', 'subject': ''}
        # Math (has digits and operators)
        if re.search(r'[\d+\-*/()]', query):
            return {'intent': 'math', 'subject': TemporalBeliefGraph.extract_subject(query)}
        # Reasoning (contains these keywords)
        if any(kw in lower for kw in ['oldest', 'taller', 'shorter', 'greater', 'younger', 'older']):
            return {'intent': 'reasoning', 'subject': TemporalBeliefGraph.extract_subject(query)}
        # Default: fact lookup
        return {'intent': 'fact', 'subject': TemporalBeliefGraph.extract_subject(query)}


# ------------------------------------------------------------------
# 8. OPTIONAL LLM REPHRASER (loads phi-2, falls back gracefully)
# ------------------------------------------------------------------
class LLMRephraser:
    def __init__(self, model_name='microsoft/phi-2'):
        self.tokenizer = None
        self.model = None
        self._load_model(model_name)

    def _load_model(self, model_name):
        try:
            logger.info(f"Loading rephraser LLM: {model_name} ...")
            self.tokenizer = AutoTokenizer.from_pretrained(model_name, trust_remote_code=True)
            if self.tokenizer is not None:
                self.tokenizer.pad_token = self.tokenizer.eos_token
            self.model = AutoModelForCausalLM.from_pretrained(
                model_name,
                torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
                device_map='auto' if torch.cuda.is_available() else None,
                trust_remote_code=True
            )
            if self.model is not None:
                self.model.eval()
            logger.info("Rephraser LLM loaded.")
        except Exception as e:
            logger.warning(f"Failed to load rephraser LLM: {e}. Will use templates.")
            self.model = None
            self.tokenizer = None

    def _generate(self, prompt: str, max_new_tokens: int = 60, temperature: float = 0.7) -> str:
        if self.model is None or self.tokenizer is None:
            return ""
        inputs = self.tokenizer(prompt, return_tensors='pt', truncation=True, max_length=512)
        if torch.cuda.is_available():
            inputs = {k: v.to('cuda') for k, v in inputs.items()}
        with torch.no_grad():
            outputs = self.model.generate(
                **inputs, max_new_tokens=max_new_tokens, temperature=temperature,
                do_sample=True, pad_token_id=self.tokenizer.eos_token_id,
                eos_token_id=self.tokenizer.eos_token_id
            )
        response = self.tokenizer.decode(outputs[0], skip_special_tokens=True)
        if response.startswith(prompt):
            response = response[len(prompt):].strip()
        sentences = re.split(r'(?<=[.!?])\s+', response)
        return sentences[0].strip() if sentences else response.strip()

    def rephrase(self, fact: str) -> str:
        if self.model is None or self.tokenizer is None or not fact:
            return ""
        prompt = f"""Rewrite the following fact in a natural, conversational way. Do not add any new information. Do not change any names, numbers, or facts.

Fact: {fact}

Rewrite:"""
        response = self._generate(prompt, max_new_tokens=60, temperature=0.7)

        # Verification: entities and numbers must match
        def extract_entities(text):
            entities = set(re.findall(r'\b[A-Z][a-z]+\b', text))
            numbers = set(re.findall(r'\b\d+\.?\d*\b', text))
            return entities, numbers

        orig_ents, orig_nums = extract_entities(fact)
        reph_ents, reph_nums = extract_entities(response)
        if orig_ents and not orig_ents.issubset(reph_ents):
            return ""
        if orig_nums and not orig_nums.issubset(reph_nums):
            return ""
        if len(response.split()) > len(fact.split()) * 1.5:
            return ""
        return response

    def is_available(self) -> bool:
        return self.model is not None and self.tokenizer is not None


# ------------------------------------------------------------------
# 9. CONTROLLER (Orchestrates everything, uses rule-based intent)
# ------------------------------------------------------------------
class Controller:
    def __init__(self, memory: MemorySystem, cal: CalibrationTracker, belief: TemporalBeliefGraph):
        self.memory = memory
        self.cal = cal
        self.belief = belief
        self.learner = AdaptiveLearner()
        self.inference = InferenceEngine(belief, self.learner)
        self.rephraser = LLMRephraser()  # optional, falls back
        self.last_query = None
        self.fallback_templates = {
            'math': ["The answer is {content}.", "I calculated {content}.", "It works out to {content}."],
            'fact': ["I know that {content}.", "The fact is: {content}.", "According to sources: {content}."],
            'reasoning': ["After reasoning, I conclude that {content}.", "My inference is: {content}."],
            'greeting': ["Hello! How can I help?", "Hi there! Ask me anything.", "Hey! What's on your mind?"]
        }

    def _handle_greeting(self) -> str:
        return random.choice(self.fallback_templates['greeting'])

    def _handle_correction(self, query: str) -> str:
        correct_part = re.sub(r'^correction:\s*', '', query, flags=re.IGNORECASE)
        if correct_part:
            prev_query = self.last_query or "unknown"
            self.learner.learn_from_correction(prev_query, correct_part, self.belief, self.memory)
            return f"Thanks! I've learned that: {correct_part}"
        return "Please provide the correction after 'correction:'."

    def _handle_math(self, query: str, subject: str) -> str:
        ev, src, raw = GroundingEngine.verify(query)
        if ev and raw > 0.5:
            conf = self.cal.calibrate(src, raw)
            self.memory.store(ev, src, conf, grounded=True)
            self.belief.add_fact(subject, "equals", ev[:100], conf, src)
            rephrased = self.rephraser.rephrase(ev) if self.rephraser.is_available() else ""
            if rephrased:
                return rephrased
            return random.choice(self.fallback_templates['math']).format(content=ev)
        return "I couldn't parse that math expression."

    def _handle_fact_lookup(self, query: str, subject: str) -> Tuple[Optional[str], bool]:
        # 1. Belief Graph
        graph_facts = self.belief.query(subject, "is")
        if graph_facts and graph_facts[0]['confidence'] > 0.7:
            fact = graph_facts[0]['object']
            rephrased = self.rephraser.rephrase(fact) if self.rephraser.is_available() else ""
            if rephrased:
                return rephrased, True
            return random.choice(self.fallback_templates['fact']).format(content=fact), True

        # 2. Memory
        mems = self.memory.retrieve(query, k=3, min_conf=0.3, require_grounded=True)
        if mems and mems[0]['confidence'] > 0.6:
            fact = mems[0]['text']
            rephrased = self.rephraser.rephrase(fact) if self.rephraser.is_available() else ""
            if rephrased:
                return rephrased, True
            return random.choice(self.fallback_templates['fact']).format(content=fact), True

        # 3. External lookup (curiosity)
        threshold = self.learner.get_curiosity_threshold()
        if CuriosityEngine.should_explore(self.memory, query, threshold):
            ev, src, raw = GroundingEngine.verify(query)
            if ev and raw > 0.5:
                conf = self.cal.calibrate(src, raw)
                self.memory.store(ev, src, conf, grounded=True)
                self.belief.add_fact(subject, "is", ev[:100], conf, src)
                rephrased = self.rephraser.rephrase(ev) if self.rephraser.is_available() else ""
                if rephrased:
                    self.learner.update_curiosity(True)
                    return rephrased, True
                self.learner.update_curiosity(False)
                return random.choice(self.fallback_templates['fact']).format(content=ev), True
            else:
                self.learner.update_curiosity(False)

        return None, False

    def reason(self, query: str) -> str:
        # Run inference in background
        self.inference.reason()

        # Classify intent (rule-based, no LLM)
        intent_data = IntentClassifier.classify(query)
        intent = intent_data['intent']
        subject = intent_data['subject']
        logger.info(f"Intent: {intent}, Subject: {subject}")

        # Handle intents
        if intent == 'greeting':
            return self._handle_greeting()

        if intent == 'correction':
            return self._handle_correction(query)

        # Store for correction context
        self.last_query = query

        # Reasoning (symbolic)
        if intent == 'reasoning':
            result = self.inference.answer_query(query)
            if result:
                rephrased = self.rephraser.rephrase(result) if self.rephraser.is_available() else result
                self.learner.update_rule_confidence(True)
                return rephrased
            else:
                self.learner.update_rule_confidence(False)

        # Math
        if intent == 'math':
            return self._handle_math(query, subject)

        # Fact lookup (default)
        answer, found = self._handle_fact_lookup(query, subject)
        if found:
            return answer

        # Unknown
        return "I don't have a reliable fact about that. Could you rephrase, ask something else, or say 'correction: <correct fact>'?"


# ------------------------------------------------------------------
# 10. MAIN AGENT
# ------------------------------------------------------------------
class CognitoStableLearner:
    def __init__(self):
        self.memory = MemorySystem()
        self.cal = CalibrationTracker()
        self.belief = TemporalBeliefGraph()
        self.controller = Controller(self.memory, self.cal, self.belief)

    def run(self):
        print("\n" + "=" * 60)
        print("V15 - THIN COGNITIVE CORE")
        print("Intent classification is rule-based. LLM (phi-2) is optional for rephrasing.")
        print("Use 'correction: <fact>' to teach the system.")
        print("Type 'exit' to quit.")
        print("=" * 60 + "\n")

        # Seed facts
        self.memory.store("The capital of France is Paris.", "seed", 0.95, grounded=True)
        self.belief.add_fact("France", "is", "Paris", 0.95, "seed")
        self.belief.add_fact("John", "older_than", "Mike", 0.9, "seed")
        self.belief.add_fact("Mike", "older_than", "Sarah", 0.9, "seed")

        while True:
            user_input = input("\nYou: ")
            if user_input.lower() in ['exit', 'quit']:
                break
            answer = self.controller.reason(user_input)
            print(f"Agent: {answer}")
            self.memory.archive()


if __name__ == "__main__":
    agent = CognitoStableLearner()
    agent.run()
