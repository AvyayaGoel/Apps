"""
shaders.py - the two V2 shader programs.

* lit    - per-body lambert+specular with hemisphere ambient and fog.
           One unit cylinder mesh is reused for springs/axes by stretching
           it between two points, so helpers cost no extra geometry code.
* ground - procedural grid disc: grid lines are computed in the fragment
           shader from world position (with fwidth AA), fading radially
           into the fog colour. No texture, no terrain meshline loop.
"""
from __future__ import annotations

from OpenGL.GL import *

LIT_VERT = """
#version 330 core
layout(location = 0) in vec3 aPos;
layout(location = 1) in vec3 aNormal;
uniform mat4 uModel;
uniform mat4 uView;
uniform mat4 uProj;
out vec3 vWorldPos;
out vec3 vNormal;
void main() {
    vec4 world = uModel * vec4(aPos, 1.0);
    vWorldPos = world.xyz;
    vNormal = mat3(uModel) * aNormal;
    gl_Position = uProj * uView * world;
}
"""

LIT_FRAG = """
#version 330 core
in vec3 vWorldPos;
in vec3 vNormal;
uniform vec4 uColor;
uniform float uOpacity;
uniform float uEmissive;
uniform vec3 uLightDir;
uniform vec3 uLightColor;
uniform vec3 uCamPos;
uniform vec3 uFogColor;
uniform float uFogDensity;
uniform float uAmbientScale;
out vec4 fragColor;
void main() {
    vec3 n = normalize(vNormal);
    vec3 l = normalize(uLightDir);
    float ndl = dot(n, l);
    float diff = clamp((ndl + 0.35) / 1.35, 0.0, 1.0);
    vec3 hemi = mix(vec3(0.16, 0.15, 0.14), vec3(0.55, 0.58, 0.62), n.y * 0.5 + 0.5) * uAmbientScale;
    vec3 v = normalize(uCamPos - vWorldPos);
    vec3 h = normalize(l + v);
    float spec = pow(max(dot(n, h), 0.0), 42.0) * 0.18;
    vec3 col = uColor.rgb * (hemi + uLightColor * diff) + spec * uLightColor;
    col += uColor.rgb * uEmissive;
    float dist = length(uCamPos - vWorldPos);
    float fog = 1.0 - exp(-uFogDensity * uFogDensity * dist * dist);
    col = mix(col, uFogColor, clamp(fog, 0.0, 1.0));
    fragColor = vec4(col, uOpacity);
}
"""

GROUND_VERT = """
#version 330 core
layout(location = 0) in vec3 aPos;
uniform mat4 uModel;
uniform mat4 uView;
uniform mat4 uProj;
out vec3 vWorldPos;
void main() {
    vec4 world = uModel * vec4(aPos, 1.0);
    vWorldPos = world.xyz;
    gl_Position = uProj * uView * world;
}
"""

GROUND_FRAG = """
#version 330 core
in vec3 vWorldPos;
uniform vec3 uBaseColor;
uniform vec3 uFogColor;
uniform vec3 uCamPos;
uniform float uFogDensity;
uniform float uFadeRadius;
uniform float uGridScale;
out vec4 fragColor;
float grid_alpha(vec2 p, float scale) {
    vec2 coord = p / scale;
    vec2 grid = abs(fract(coord - 0.5) - 0.5) / fwidth(coord);
    float line = min(grid.x, grid.y);
    return 1.0 - min(line, 1.0);
}
void main() {
    float dist_cam = length(uCamPos - vWorldPos);
    float fog = 1.0 - exp(-uFogDensity * uFogDensity * dist_cam * dist_cam);
    vec3 col = mix(uBaseColor, uFogColor, clamp(fog, 0.0, 1.0));
    float r = length(vWorldPos.xz);
    float fade = 1.0 - smoothstep(uFadeRadius * 0.45, uFadeRadius, r);
    float minor = grid_alpha(vWorldPos.xz, uGridScale);
    float major = grid_alpha(vWorldPos.xz, uGridScale * 5.0);
    col = mix(col, vec3(1.0), minor * 0.10 * fade);
    col = mix(col, vec3(1.0), major * 0.18 * fade);
    fragColor = vec4(col, 1.0);
}
"""

TEXTURED_VERT = """
#version 330 core
layout(location = 0) in vec3 aPos;
layout(location = 1) in vec3 aNormal;
layout(location = 2) in vec2 aUv;
uniform mat4 uModel;
uniform mat4 uView;
uniform mat4 uProj;
out vec3 vWorldPos;
out vec3 vNormal;
out vec2 vUv;
void main() {
    vec4 world = uModel * vec4(aPos, 1.0);
    vWorldPos = world.xyz;
    vNormal = mat3(uModel) * aNormal;
    vUv = aUv;
    gl_Position = uProj * uView * world;
}
"""

TEXTURED_FRAG = """
#version 330 core
in vec3 vWorldPos;
in vec3 vNormal;
in vec2 vUv;
uniform sampler2D uTexture;
uniform vec4 uColor;
uniform float uOpacity;
uniform float uEmissive;
uniform vec3 uLightDir;
uniform vec3 uLightColor;
uniform vec3 uCamPos;
uniform vec3 uFogColor;
uniform float uFogDensity;
uniform float uAmbientScale;
out vec4 fragColor;
void main() {
    vec3 tex = texture(uTexture, vUv).rgb;
    vec3 base = tex * uColor.rgb;
    vec3 n = normalize(vNormal);
    vec3 l = normalize(uLightDir);
    float ndl = dot(n, l);
    float diff = clamp((ndl + 0.35) / 1.35, 0.0, 1.0);
    vec3 hemi = mix(vec3(0.16, 0.15, 0.14), vec3(0.55, 0.58, 0.62), n.y * 0.5 + 0.5) * uAmbientScale;
    vec3 v = normalize(uCamPos - vWorldPos);
    vec3 h = normalize(l + v);
    float spec = pow(max(dot(n, h), 0.0), 42.0) * 0.18;
    vec3 col = base * (hemi + uLightColor * diff) + spec * uLightColor;
    col += base * uEmissive;
    float dist = length(uCamPos - vWorldPos);
    float fog = 1.0 - exp(-uFogDensity * uFogDensity * dist * dist);
    col = mix(col, uFogColor, clamp(fog, 0.0, 1.0));
    fragColor = vec4(col, uOpacity);
}
"""

SKY_VERT = """
#version 330 core
layout(location = 0) in vec3 aPos;
uniform mat4 uModel;
uniform mat4 uView;
uniform mat4 uProj;
out vec3 vWorldPos;
void main() {
    vec4 world = uModel * vec4(aPos, 1.0);
    vWorldPos = world.xyz;
    gl_Position = uProj * uView * world;
}
"""

SKY_FRAG = """
#version 330 core
in vec3 vWorldPos;
uniform vec3 uZenith;
uniform vec3 uHorizon;
uniform vec3 uGroundHaze;
uniform vec3 uSunDir;
uniform vec3 uSunColor;
uniform vec3 uCamPos;
out vec4 fragColor;
void main() {
    vec3 dir = normalize(vWorldPos - uCamPos);
    float h = clamp(dir.y, -1.0, 1.0);
    vec3 col = mix(uHorizon, uZenith, pow(clamp(h, 0.0, 1.0), 0.62));
    col = mix(col, uGroundHaze, clamp(-h * 3.0, 0.0, 1.0));
    float sun_amt = max(dot(dir, normalize(uSunDir)), 0.0);
    col += uSunColor * (pow(sun_amt, 350.0) * 1.6 + pow(sun_amt, 8.0) * 0.16);
    fragColor = vec4(col, 1.0);
}
"""

SIMPLE_VERT = """
#version 330 core
layout(location = 0) in vec3 aPos;
uniform mat4 uMVP;
uniform float uPointSize;
void main() {
    gl_PointSize = uPointSize;
    gl_Position = uMVP * vec4(aPos, 1.0);
}
"""

SIMPLE_FRAG = """
#version 330 core
uniform vec4 uColor;
out vec4 fragColor;
void main() {
    fragColor = uColor;
}
"""


class ShaderProgram:
    def __init__(self, vertex_src: str, fragment_src: str, name: str) -> None:
        self.name = name
        self.program = glCreateProgram()
        vert = self._compile(GL_VERTEX_SHADER, vertex_src)
        frag = self._compile(GL_FRAGMENT_SHADER, fragment_src)
        glAttachShader(self.program, vert)
        glAttachShader(self.program, frag)
        glLinkProgram(self.program)
        if glGetProgramiv(self.program, GL_LINK_STATUS) != GL_TRUE:
            log = glGetProgramInfoLog(self.program)
            raise RuntimeError(
                f"Shader link failed ({name}):\n{log.decode(errors='ignore') if isinstance(log, bytes) else log}")
        glDeleteShader(vert)
        glDeleteShader(frag)
        self._locations: dict[str, int] = {}

    @staticmethod
    def _compile(stage: int, src: str) -> int:
        shader = glCreateShader(stage)
        glShaderSource(shader, src)
        glCompileShader(shader)
        if glGetShaderiv(shader, GL_COMPILE_STATUS) != GL_TRUE:
            log = glGetShaderInfoLog(shader)
            raise RuntimeError(
                f"Shader compile failed:\n{log.decode(errors='ignore') if isinstance(log, bytes) else log}")
        return shader

    def use(self) -> None:
        glUseProgram(self.program)

    def loc(self, name: str) -> int:
        if name not in self._locations:
            self._locations[name] = glGetUniformLocation(self.program, name)
        return self._locations[name]

    def set_mat4(self, name: str, values) -> None:
        glUniformMatrix4fv(self.loc(name), 1, GL_FALSE, tuple(float(v) for v in values))

    def set_vec3(self, name: str, values) -> None:
        glUniform3f(self.loc(name), float(values[0]), float(values[1]), float(values[2]))

    def set_vec4(self, name: str, values) -> None:
        glUniform4f(self.loc(name), float(values[0]), float(values[1]), float(values[2]), float(values[3]))

    def set_float(self, name: str, value: float) -> None:
        glUniform1f(self.loc(name), float(value))

    def dispose(self) -> None:
        if self.program:
            glDeleteProgram(self.program)
            self.program = 0
