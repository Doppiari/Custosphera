#version 440
// SPDX-License-Identifier: GPL-3.0-or-later
// The original Custosphera Guardian, approved by the owner on 2026-12-08.
// Source: the owner's custosphera-mockup, shaders/custode.frag of
// 2026-12-01, kept unchanged below this header except PLACEMENT: zoom and
// lift size and move the Guardian in its frame (1 and 0 draw the original).
// Il Custode: a hooded guardian built from geometry B, holding its sphere.
// The two arcs are its mantle plates, the 12 o'clock cut is its hood, the
// core is the sphere it holds; its eyes take the sphere's colour.
// Mockup shader for Custosphera.

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float time;
    float aspect;
    float eyes;      // 1 open, 0 closed (the blink is added here)
    float lit;       // sphere light, 0..1
    float motion;    // 1 alive, 0 reduced motion
    float pulse;     // 0..1, a light sent from the sphere (a Machine started)
    float pixel;     // 1 / output height
    vec2 pointer;    // -1..1 over the desktop
    vec4 colour;     // the sphere's colour (sRGB)
    float zoom;      // PLACEMENT: the Guardian's size against the frame
    float lift;      // PLACEMENT: vertical shift, in frame heights / zoom
};

const float PI = 3.14159265;

float hash(vec2 p)
{
    p = fract(p * vec2(123.34, 456.21));
    p += dot(p, p + 45.32);
    return fract(p.x * p.y);
}

float vnoise(vec2 p)
{
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash(i);
    float b = hash(i + vec2(1.0, 0.0));
    float c = hash(i + vec2(0.0, 1.0));
    float d = hash(i + vec2(1.0, 1.0));
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

float fbm(vec2 p, int octaves)
{
    float s = 0.0;
    float a = 0.5;
    for (int i = 0; i < 6; i++) {
        if (i >= octaves) break;
        s += a * vnoise(p);
        p = p * 2.03 + vec2(17.1, 3.7);
        a *= 0.5;
    }
    return s;
}

vec3 toLinear(vec3 c) { return pow(c, vec3(2.2)); }

// ---- geometry, in output-height units, y up ----
float R;
vec2 centre;

float arcsSdf(vec2 p)
{
    vec2 d = p - centre;
    float r = length(d);
    float ann = max(0.685 * R - r, r - R);
    return max(ann, 0.41 * R - abs(d.x));
}

float hoodSdf(vec2 p, float hy)
{
    vec2 d = p - vec2(centre.x, hy);
    float rx = 0.205 * R * (1.0 - 0.42 * pow(clamp(d.y / (0.28 * R), 0.0, 1.0), 1.6));
    float ry = 0.27 * R;
    vec2 q = d / vec2(rx, ry);
    float k0 = length(q);
    float k1 = length(d / vec2(rx * rx, ry * ry));
    return k0 * (k0 - 1.0) / max(k1, 1e-5);
}

float mantleSdf(vec2 p, float top, float t)
{
    vec2 d = p - centre;
    if (p.y > top)
        return length(vec2(d.x, p.y - top)) - 0.23 * R;
    float k = clamp((top - p.y) / (top + 0.55), 0.0, 1.0);
    float shoulder = 1.0 - exp(-k * 9.0);
    float half_ = 0.23 * R + 0.95 * R * shoulder + 0.75 * R * pow(k, 1.6);
    // the hem sways a little
    half_ += 0.14 * R * (fbm(vec2(p.y * 6.0 + 40.0, t * 0.05), 4) - 0.5) * k;
    return abs(d.x) - half_;
}

float heightOf(float sdf, float width) { return sqrt(smoothstep(0.0, width, -sdf)); }

void main()
{
    float t = time * motion;
    vec2 uv = qt_TexCoord0;
    vec2 p = vec2((uv.x - 0.5) * aspect, 0.5 - uv.y) / zoom + vec2(0.0, lift); // PLACEMENT
    vec3 C = toLinear(colour.rgb);

    // breathing and a little parallax toward the pointer
    float breath = 1.0 + 0.007 * sin(t * 0.8) * motion;
    vec2 par = pointer * vec2(0.006, -0.004) * motion;
    R = 0.29 * breath;
    centre = vec2(0.0, -0.075) + par;

    vec2 d = p - centre;
    float r = length(d);
    float coreR = 0.413 * R;
    float sph = r - coreR;
    float distSph = max(sph, 0.0);
    float hy = centre.y + 0.98 * R;
    float top = hy - 0.12 * R;

    // ---- ground ----
    vec3 ground = toLinear(vec3(0.027, 0.035, 0.051));
    vec3 deep = toLinear(vec3(0.063, 0.082, 0.114));
    float v = clamp(1.0 - length(vec2(p.x * 0.7, p.y - centre.y)) * 1.3, 0.0, 1.0);
    vec3 col = mix(ground, deep, pow(v, 1.5));

    float L = lit;
    float fogN = fbm(p * 3.2 + vec2(5.0, -t * 0.03), 5);
    col += C * (exp(-distSph * 10.0) * 0.07 + exp(-distSph * 3.0) * 0.012) * (0.35 + 0.9 * fogN) * L;
    // floor glow
    col += C * smoothstep(0.03, 0.0, abs(p.y + 0.43)) * exp(-abs(p.x) * 2.5) * 0.03 * L;

    // a light sent outward when a Machine starts: an expanding ring
    float wave = abs(r - (coreR + pulse * 1.1)) ;
    col += C * exp(-wave * 60.0) * (1.0 - pulse) * step(0.001, pulse) * 0.5;

    // ---- mantle ----
    float m = mantleSdf(p, top, t);
    float mIn = smoothstep(0.0015, -0.0015, m);
    if (mIn > 0.0) {
        float e = pixel * 2.0;
        float h0 = heightOf(m, 0.05);
        float hx = heightOf(mantleSdf(p + vec2(e, 0.0), top, t), 0.05);
        float hyy = heightOf(mantleSdf(p + vec2(0.0, e), top, t), 0.05);
        vec3 n = normalize(vec3(-(hx - h0) / e * 0.05, -(hyy - h0) / e * 0.05, 1.0));
        float lam = clamp(dot(n, normalize(vec3(-0.55, 0.65, 0.52))), 0.0, 1.0);
        float folds = fbm(vec2(p.x * 9.0 + 3.0, p.y * 1.4), 4);
        float folds2 = fbm(vec2(p.x * 22.0, p.y * 3.0), 3);
        vec3 cloth = toLinear(vec3(0.063, 0.078, 0.106)) * (0.35 + 0.65 * folds + 0.2 * folds2) * (0.45 + 0.75 * lam);
        cloth += C * exp(-distSph * 13.0) * (0.1 + 0.35 * folds) * 0.35 * L;
        float rim = smoothstep(-0.012, 0.0, m) * smoothstep(0.0, 0.25, p.y + 0.2);
        cloth += vec3(0.10, 0.11, 0.13) * rim * 0.8;
        col = mix(col, cloth, mIn);
    }

    // ---- hood and face ----
    float hd = hoodSdf(p, hy);
    float hIn = smoothstep(0.0015, -0.0015, hd);
    if (hIn > 0.0) {
        float e = pixel * 2.0;
        float h0 = heightOf(hd, 0.03);
        float hx = heightOf(hoodSdf(p + vec2(e, 0.0), hy), 0.03);
        float hyy = heightOf(hoodSdf(p + vec2(0.0, e), hy), 0.03);
        vec3 n = normalize(vec3(-(hx - h0) / e * 0.03, -(hyy - h0) / e * 0.03, 1.0));
        float lam = clamp(dot(n, normalize(vec3(-0.55, 0.65, 0.52))), 0.0, 1.0);
        float tex = fbm(vec2(p.x * 14.0 + 9.0, p.y * 6.0), 4);
        vec3 hc = toLinear(vec3(0.102, 0.122, 0.161)) * (0.5 + 0.6 * tex) * (0.3 + 0.9 * lam);
        hc += C * exp(-distSph * 6.0) * smoothstep(hy + 0.1 * R, hy - 0.3 * R, p.y) * 0.6 * 0.35 * L;
        float hrim = smoothstep(-0.006, 0.0, hd) * smoothstep(hy - 0.1 * R, hy + 0.2 * R, p.y);
        hc += vec3(0.16, 0.17, 0.19) * hrim;
        col = mix(col, hc, hIn);
        vec2 fd = (p - vec2(centre.x, hy - 0.03 * R)) / vec2(0.128 * R, 0.15 * R);
        float fIn = smoothstep(1.03, 0.97, length(fd)) * hIn;
        vec3 voidc = vec3(0.003, 0.003, 0.004) + C * exp(-distSph * 9.0) * 0.08 * L;
        col = mix(col, voidc, fIn);
    }

    // ---- stone arcs ----
    float a = arcsSdf(p);
    float aIn = smoothstep(0.0012, -0.0012, a);
    if (aIn > 0.0) {
        float e = pixel * 1.5;
        float h0 = heightOf(a, 0.022);
        float hx = heightOf(arcsSdf(p + vec2(e, 0.0)), 0.022);
        float hyy = heightOf(arcsSdf(p + vec2(0.0, e)), 0.022);
        vec3 n = normalize(vec3(-(hx - h0) / e * 0.022, -(hyy - h0) / e * 0.022, 1.0));
        vec3 l = normalize(vec3(-0.55, 0.65, 0.52));
        float lam = clamp(dot(n, l), 0.0, 1.0);
        float spec = pow(clamp(dot(n, normalize(l + vec3(0.0, 0.0, 1.0))), 0.0, 1.0), 40.0);
        float stone = fbm((p - par) * 30.0 + 1.0, 6);
        float vein = smoothstep(0.47, 0.5, fbm((p - par) * 7.0 + vec2(11.0, -3.0), 4));
        float grain = vnoise((p - par) * 520.0);
        float base = 0.13 + 0.12 * stone + 0.025 * grain - 0.03 * vein;
        vec3 sc = vec3(base, base * 1.01, base * 1.06) * (0.25 + 1.15 * lam) + spec * 0.18;
        float inner = exp(-max(r - 0.685 * R, 0.0) * 55.0);
        sc += C * inner * 0.75 * L * (0.6 + 0.4 * stone);
        sc *= 0.4 + 0.6 * smoothstep(-0.5, 0.25, p.y);
        col = mix(col, sc, aIn);
    }

    // ---- containment ring ----
    float rd = abs(r - 0.555 * R) - 0.0285 * R;
    float rIn = smoothstep(0.0012, -0.0012, rd);
    if (rIn > 0.0) {
        float lam = clamp(0.5 + 0.5 * dot(normalize(d), normalize(vec2(-0.55, 0.65))) * sign(r - 0.555 * R), 0.0, 1.0);
        vec3 rc = vec3(0.035, 0.04, 0.05) * (0.4 + 1.2 * lam) + C * (0.08 * L + 0.5 * L * exp(-abs(rd) * 1400.0));
        col = mix(col, rc, rIn);
    }

    // ---- the sphere ----
    float sIn = smoothstep(0.0015, -0.0015, sph);
    if (sIn > 0.0) {
        vec2 s = d / coreR;
        float rr = clamp(length(s), 0.0, 1.0);
        float nz = sqrt(max(0.0, 1.0 - rr * rr));
        // a slow turn: sample the swirl on the sphere's surface
        vec2 w = s / (0.6 + 0.4 * nz);
        float swirl = fbm(w * 2.6 + vec2(fbm(w * 1.7 + vec2(4.0, t * 0.2), 3) * 1.6 + t * 0.1, 0.0), 5);
        float energy = (0.15 + 1.6 * pow(swirl, 2.2)) * (0.35 + 0.65 * nz);
        float hot = pow(nz, 4.0);
        vec3 sc = C * energy * 0.85 + (C * 0.25 + 0.75) * hot * 0.35 * (0.2 + swirl * swirl);
        float fres = pow(1.0 - nz, 2.5);
        vec3 irid = 0.5 + 0.5 * cos(2.0 * PI * (fres * 1.6 + vec3(0.0, 0.33, 0.67)));
        sc += C * fres * 0.9 + irid * fres * 0.08;
        sc += exp(-(pow(s.x + 0.38, 2.0) + pow(s.y - 0.42, 2.0)) / 0.012) * 0.9;
        sc *= mix(0.35, 1.0, L);
        col = mix(col, sc, sIn);
    }
    col += C * exp(-distSph * 18.0) * 0.18 * L * (1.0 - sIn);

    // ---- eyes ----
    float ph = fract(time / 6.7 + 0.31);
    float blink = 1.0 - smoothstep(0.0, 0.013, abs(ph - 0.5));
    float ph2 = fract(time / 6.7 + 0.31 - 0.035);
    blink = max(blink, (1.0 - smoothstep(0.0, 0.011, abs(ph2 - 0.5))) * step(0.5, hash(vec2(floor(time / 6.7), 3.0))));
    float open = eyes * (1.0 - blink * motion);
    float eyesY = hy - 0.035 * R;
    float eyeD = 9.0;
    vec2 look = pointer * vec2(0.012, -0.006) * R * motion;
    for (int i = 0; i < 2; i++) {
        float sgn = i == 0 ? -1.0 : 1.0;
        vec2 e = p - vec2(centre.x + sgn * 0.058 * R, eyesY) - look;
        float ang = sgn * 0.32;
        vec2 q = vec2(cos(ang) * e.x + sin(ang) * e.y, -sin(ang) * e.x + cos(ang) * e.y);
        float ax = 0.036 * R;
        float by = mix(0.0018 * R, 0.011 * R, open);
        // lid line when closed, an almond when open
        float lx = clamp(q.x, -ax, ax);
        float lineD = length(q - vec2(lx, -0.25 * ax * (1.0 - (lx / ax) * (lx / ax)) * (1.0 - open))) - by * 0.9;
        float k0 = length(q / vec2(ax, by));
        float k1 = length(q / vec2(ax * ax, by * by));
        float almond = k0 * (k0 - 1.0) / max(k1, 1e-5);
        eyeD = min(eyeD, open < 0.25 ? lineD : almond);
    }
    float eStrength = mix(0.12, 1.0, eyes);
    float core = smoothstep(0.0011, -0.0011, eyeD);
    float glow = exp(-max(eyeD, 0.0) * 260.0) * 0.9 + exp(-max(eyeD, 0.0) * 55.0) * 0.25;
    col += (C * glow * 1.6 * (0.4 + 0.6 * open) + (C * 0.35 + 0.65) * core * 2.2) * eStrength;

    // ---- motes rising around the sphere ----
    float motes = 0.0;
    for (int layer = 0; layer < 3; layer++) {
        float fl = float(layer);
        float density = 14.0 + fl * 9.0;
        vec2 q = p * density + vec2(fl * 7.3, -t * (0.35 + 0.15 * fl));
        vec2 cell = floor(q);
        vec2 f = fract(q) - 0.5;
        float hsh = hash(cell + fl * 13.0);
        vec2 off = vec2(hash(cell + 1.7), hash(cell + 9.1)) - 0.5;
        float size = (0.04 + 0.1 * pow(hash(cell + 4.4), 3.0)) * (1.0 + fl * 0.3);
        float twinkle = 0.6 + 0.4 * sin(t * (1.0 + hsh * 2.0) + hsh * 30.0);
        float md = length(f - off * 0.7);
        motes += step(0.72, hsh) * exp(-md * md / (size * size * 0.08)) * twinkle;
    }
    col += (C * 0.7 + 0.3) * motes * exp(-distSph * 5.0) * 0.55 * L;

    // ---- tone ----
    col = col / (1.0 + col * 0.55);
    float vig = 1.0 - 0.55 * smoothstep(0.35, 1.05, length(vec2(p.x / 0.95, p.y)));
    col *= vig;
    col = pow(max(col, 0.0), vec3(1.0 / 2.2));
    col += (hash(uv * 1000.0 + fract(t)) - 0.5) * (1.6 / 255.0);
    fragColor = vec4(col, 1.0) * qt_Opacity;
}
