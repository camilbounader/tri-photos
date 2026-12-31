// Retouche sur la puce graphique : mêmes curseurs que l'outil « Retoucher » du PC (developpement.py)
import { flouter } from "./mesures.js";

export const NEUTRE = { ev: 0, ct: 0, hl: 0, om: 0, bl: 0, nr: 0, te: 0, ti: 0, vi: 0, sa: 0, cl: 0, ne: 0, an: 0, crop: null };
export const reglagesAuto = cle => ({ ...NEUTRE, ev: Math.round(Math.min(0.75, Math.max(-0.75, 0.7 * Math.log2(0.18 / Math.max(cle, 1e-4)))) * 4) / 4, hl: 35, om: 25, ct: 10, cl: 20, vi: 15 });
export const estNeutre = r => !r || Object.keys(NEUTRE).every(k => k === "crop" ? !r.crop : !r[k]);

const VS = `#version 300 es
in vec2 p; out vec2 o; void main(){ o = vec2(p.x, 1. - p.y); gl_Position = vec4(p * 2. - 1., 0, 1); }`;
const FS = `#version 300 es
precision highp float;
in vec2 o; out vec4 sortie;
uniform sampler2D img, base; uniform vec4 crop; uniform vec2 dim, rayon; uniform float an, zoom;
uniform float ev, ct, hl, om, bl, nr, te, ti, vi, sa, cl, ne;
const vec3 K = vec3(.2126, .7152, .0722), Y6 = vec3(.299, .587, .114);
vec3 lineaire(vec3 c){ return mix(c / 12.92, pow((c + .055) / 1.055, vec3(2.4)), step(.04045, c)); }
vec3 srgb(vec3 c){ c = clamp(c, 0., 1.); return mix(c * 12.92, 1.055 * pow(c, vec3(1. / 2.4)) - .055, step(.0031308, c)); }
vec3 epaule(vec3 x){ return mix(x, .75 + .25 * (1. - exp(-(x - .75) / .25)), step(.75, x)); }
float douce(float z){ return log(1. + exp(clamp(3. * z, -30., 30.))) / 3.; }
float local(float b){ return -hl * .8 * douce(b + 1.6) + om * .6 * douce(-3.2 - b); }
float lum(vec2 u){ return dot(texture(img, u).rgb, Y6); }
void main(){
  vec2 u = crop.xy + o * crop.zw, d = (u - .5) * dim / zoom; float s = sin(an), c = cos(an);
  u = vec2(c * d.x + s * d.y, -s * d.x + c * d.y) / dim + .5;
  vec3 src = texture(img, u).rgb, x = lineaire(src); vec2 b = texture(base, u).rg + ev;
  vec3 g = exp2(vec3(.35 * te, -.25 * ti, -.35 * te)); x *= g / dot(g, K) * exp2(ev);
  x *= exp2(local(b.r));
  vec3 r = srgb(epaule(x)); float y0 = dot(r, Y6), y = y0, yc;
  y += .30 * bl * y * y * y; y += .12 * nr * pow(1. - clamp(y, 0., 1.), 4.);
  yc = clamp(y, 0., 1.); y += ct * .9 * (yc * yc * (3. - 2. * yc) - yc);
  if (cl != 0.) { float f = srgb(epaule(vec3(exp2(b.g + local(b.g))))).r, q = 2. * clamp(y, 0., 1.) - 1.; y += cl * .7 * (y - f) * (1. - q * q); }
  if (ne != 0.) {
    vec2 a = rayon, e = rayon * .7071;
    float m = (4. * lum(u) + lum(u + vec2(a.x, 0)) + lum(u - vec2(a.x, 0)) + lum(u + vec2(0, a.y)) + lum(u - vec2(0, a.y))
      + lum(u + e) + lum(u - e) + lum(u + vec2(e.x, -e.y)) + lum(u + vec2(-e.x, e.y))) / 12.;
    y += ne * 2. * (dot(src, Y6) - m);
  }
  r = clamp(r, 0., 1.) * clamp((clamp(y, 0., 1.2) + 1e-4) / (y0 + 1e-4), 0., 4.); r = clamp(r, 0., 1.);
  float mx = max(r.r, max(r.g, r.b)), mn = min(r.r, min(r.g, r.b)), k = (mx - mn) / (mx + 1e-6), gr = dot(r, Y6);
  r = gr + (r - gr) * (1. + sa) * (1. + vi * (1. - k) * (vi > 0. ? 1. : .6));
  sortie = vec4(clamp(r, 0., 1.), 1);
}`;

export class Atelier {
  constructor() {
    this.toile = document.createElement("canvas");
    const gl = this.gl = this.toile.getContext("webgl2", { preserveDrawingBuffer: true, antialias: false, alpha: false });
    if (!gl) throw new Error("La retouche ne peut pas démarrer sur ce navigateur.");
    const pr = this.pr = gl.createProgram();
    for (const [t, s] of [[gl.VERTEX_SHADER, VS], [gl.FRAGMENT_SHADER, FS]]) {
      const h = gl.createShader(t); gl.shaderSource(h, s); gl.compileShader(h);
      if (!gl.getShaderParameter(h, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(h));
      gl.attachShader(pr, h);
    }
    gl.linkProgram(pr); gl.useProgram(pr);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
    const a = gl.getAttribLocation(pr, "p"); gl.enableVertexAttribArray(a); gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0);
    this.u = n => gl.getUniformLocation(pr, n);
    this.max = Math.min(gl.getParameter(gl.MAX_TEXTURE_SIZE), gl.getParameter(gl.MAX_RENDERBUFFER_SIZE), ...gl.getParameter(gl.MAX_VIEWPORT_DIMS));
  }
  charger(source) { // canevas à l'endroit
    const gl = this.gl; let s = source; const f = Math.min(1, this.max / Math.max(s.width, s.height));
    this.reduite = f < 1;
    if (f < 1) { s = new OffscreenCanvas(Math.floor(s.width * f), Math.floor(s.height * f)); const x = s.getContext("2d"); x.imageSmoothingQuality = "high"; x.drawImage(source, 0, 0, s.width, s.height) }
    this.w = s.width; this.h = s.height;
    if (this.tx) { gl.deleteTexture(this.tx); gl.deleteTexture(this.tb) }
    const texture = (n, filtre) => { const t = gl.createTexture(); gl.activeTexture(gl.TEXTURE0 + n); gl.bindTexture(gl.TEXTURE_2D, t);
      for (const [k, v] of [[gl.TEXTURE_WRAP_S, gl.MIRRORED_REPEAT], [gl.TEXTURE_WRAP_T, gl.MIRRORED_REPEAT], [gl.TEXTURE_MIN_FILTER, filtre], [gl.TEXTURE_MAG_FILTER, gl.LINEAR]]) gl.texParameteri(gl.TEXTURE_2D, k, v); return t };
    this.tx = texture(0, gl.LINEAR_MIPMAP_LINEAR);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, s); gl.generateMipmap(gl.TEXTURE_2D);
    if (gl.getError()) throw new Error("Pas assez de mémoire graphique pour cette photo.");
    // Luminosité lissée (en log) : corrige des zones entières sans écraser les détails
    const k = 256 / Math.max(this.w, this.h), w = Math.max(2, Math.round(this.w * k)), h = Math.max(2, Math.round(this.h * k)), c = new OffscreenCanvas(w, h), x = c.getContext("2d", { willReadFrequently: true });
    x.imageSmoothingQuality = "high"; x.drawImage(s, 0, 0, w, h);
    const px = x.getImageData(0, 0, w, h).data, L = new Float32Array(w * h), li = v => v <= 10.31 ? v / 3294.6 : ((v / 255 + .055) / 1.055) ** 2.4;
    for (let i = 0; i < L.length; i++) L[i] = Math.log2(Math.max(1e-5, .2126 * li(px[i * 4]) + .7152 * li(px[i * 4 + 1]) + .0722 * li(px[i * 4 + 2])));
    const B = new Float32Array(w * h);
    for (let y = 0; y < h; y++) for (let X = 0; X < w; X++) {
      const v0 = L[y * w + X]; let s = 0, t = 0;
      for (let j = Math.max(0, y - 4); j <= Math.min(h - 1, y + 4); j++) for (let i = Math.max(0, X - 4); i <= Math.min(w - 1, X + 4); i++) {
        const v = L[j * w + i], p = Math.exp(-((v - v0) ** 2) / 2.88 - ((i - X) ** 2 + (j - y) ** 2) / 32); s += p * v; t += p;
      }
      B[y * w + X] = s / t;
    }
    const G = flouter(L, w, h, 2), d = new Float32Array(w * h * 2);
    for (let i = 0; i < B.length; i++) { d[2 * i] = B[i]; d[2 * i + 1] = G[i] }
    this.tb = texture(1, gl.LINEAR);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG16F, w, h, 0, gl.RG, gl.FLOAT, d);
  }
  taille(r, recadrer = true) { const c = recadrer && r.crop || [0, 0, 1, 1]; return [Math.max(2, Math.round(this.w * c[2])), Math.max(2, Math.round(this.h * c[3]))] }
  rendre(r, coteMax = 0, recadrer = true) { // dessine dans this.toile
    const gl = this.gl, c = recadrer && r.crop || [0, 0, 1, 1]; let [W, H] = this.taille(r, recadrer);
    if (coteMax && Math.max(W, H) > coteMax) { const f = coteMax / Math.max(W, H); W = Math.round(W * f); H = Math.round(H * f) }
    if (this.toile.width !== W || this.toile.height !== H) { this.toile.width = W; this.toile.height = H }
    gl.viewport(0, 0, W, H);
    const a = (r.an || 0) * Math.PI / 180, q = Math.max(this.w / this.h, this.h / this.w), ry = Math.max(.7, 1.6 * Math.max(this.w, this.h) / 6000, this.w * c[2] / W);
    gl.uniform1i(this.u("img"), 0); gl.uniform1i(this.u("base"), 1); gl.uniform4f(this.u("crop"), ...c); gl.uniform2f(this.u("dim"), this.w, this.h);
    gl.uniform2f(this.u("rayon"), ry / this.w, ry / this.h); gl.uniform1f(this.u("an"), a); gl.uniform1f(this.u("zoom"), Math.cos(a) + Math.sin(Math.abs(a)) * q);
    for (const k of ["ct", "hl", "om", "bl", "nr", "te", "ti", "vi", "sa", "cl", "ne"]) gl.uniform1f(this.u(k), (r[k] || 0) / 100);
    gl.uniform1f(this.u("ev"), r.ev || 0);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    if (gl.isContextLost()) throw new Error("Le téléphone manque de mémoire graphique : ferme d'autres applis et réessaie.");
    return this.toile;
  }
  fermer() { this.gl.getExtension("WEBGL_lose_context")?.loseContext(); this.toile.width = this.toile.height = 1 }
}
