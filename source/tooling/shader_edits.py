"""Pixel-identical shader optimisations for aurora's lib/gx/shader.cpp, as (old, new) pairs.

Proof and measurements: work/shaderlab (every shader's GPU code, old and new, run on the same inputs).
 1 texture samples and constants are 0..1: no wrap to 8 bits
 2 registers stay whole numbers 0..255 between TEV stages
 3 the combiner runs in floats that hold whole numbers exactly: no conversions, no 32-bit multiply
 4 terms that are constant in a stage are left out
 5 a clamp only where the range can be left
 6 the final wrap keeps its exact bits in half the work
 7 projected texture coordinates without a branch
 8 unaligned vertex words without a branch, neighbours loaded once
 9 shorter byte swap
10 the light loop visits only lights that are on
"""
SHADER_EDITS = [
    # ---- 1-6: the TEV combiner ----
    ("wgpu::ShaderModule build_shader(const ShaderConfig& config) noexcept {\n",
     r'''// TEV in whole numbers held by floats. A value here is the 8-bit (or signed 11-bit) register value itself.
struct ByteArg {
  std::string expr;
  float lo = 0.f, hi = 255.f;
  [[nodiscard]] bool is(float v) const noexcept { return lo == v && hi == v; }
};
struct ByteReg {
  ByteArg v[2]{{"0.0", 0.f, 0.f}, {"0.0", 0.f, 0.f}}; // rgb, a
  bool fromStage[2]{};
};

static bool tev_is_compare(GXTevOp op) noexcept { return op != GX_TEV_ADD && op != GX_TEV_SUB; }

static ByteArg byte_const(float v) { return {fmt::format("{:.1f}", v), v, v}; }

struct ByteTev {
  const ShaderConfig& config;
  std::string& out;
  std::array<ByteReg, 4> regs{};
  std::array<bool, 32> sampled{};
  std::array<std::array<bool, 2>, 2> rast{};

  static std::string splat(std::string e, bool alpha) { return alpha ? std::move(e) : fmt::format("vec3f({})", e); }

  std::string tex(size_t stage) {
    if (!sampled[stage]) {
      out += fmt::format("\n    let tb{0} = round(sampled{0} * 255.0);", stage);
      sampled[stage] = true;
    }
    return fmt::format("tb{}", stage);
  }
  std::string ras(u32 idx, bool wrap) {
    if (!rast[idx][wrap]) {
      out += wrap ? fmt::format("\n    let rw{0} = tev_wrap_byte_vec4f(rast{0});", idx)
                  : fmt::format("\n    let rb{0} = round(rast{0} * 255.0);", idx);
      rast[idx][wrap] = true;
    }
    return fmt::format("{}{}", wrap ? "rw" : "rb", idx);
  }
  // wrap: inputs a, b and c keep only 8 bits; d keeps its sign and 11 bits.
  ByteArg reg(u32 r, bool wantAlpha, bool alpha, bool wrap) {
    const auto& s = regs[r].v[wantAlpha];
    if (s.lo == s.hi && (!wrap || (s.lo >= 0.f && s.lo <= 255.f))) return byte_const(s.lo);
    if (s.lo == s.hi) { // the original arithmetic wraps every register value to its low 8 bits, except -768
      return byte_const(s.lo == -768.f ? 256.f : static_cast<float>(static_cast<int>(s.lo) & 255));
    }
    ByteArg a = s;
    if (wrap && (s.lo < 0.f || s.hi > 255.f)) {
      const auto f = wantAlpha ? "f32"sv : "vec3f"sv;
      if (regs[r].fromStage[wantAlpha]) {
        a = {fmt::format("tev_wrap_wide_{}({})", f, s.expr), 0.f, 256.f};
      } else {
        a = {fmt::format("({0} - floor({0} / 256.0) * 256.0)", s.expr), 0.f, 255.f};
      }
    }
    if (wantAlpha && !alpha) a.expr = splat(a.expr, false);
    return a;
  }
  ByteArg fraction(int eighths) { return byte_const(std::floor(static_cast<float>(eighths) / 8.f * 255.f + 0.5f)); }
  ByteArg channel(size_t idx, const TevStage& stage, bool wantAlpha, bool alpha, bool wrap) {
    if (stage.channelId == GX_COLOR_ZERO || stage.channelId == GX_COLOR_NULL) return byte_const(0.f);
    if (is_alpha_bump_channel(stage.channelId)) {
      std::string e = alpha_bump_sel(idx, config, stage);
      if (e == "0.0") return byte_const(0.f);
      if (stage.channelId == GX_ALPHA_BUMPN) e = fmt::format("({} * (255.0 / 248.0))", e);
      return {splat(fmt::format("round({} * 255.0)", e), alpha)};
    }
    const auto& swap = config.tevSwapTable[stage.tevSwapRas];
    const auto name = ras(color_channel(stage.channelId), wrap);
    std::string e = wantAlpha ? splat(fmt::format("{}.{}", name, chan_comp(swap.alpha)), alpha)
                              : fmt::format("{}.{}{}{}", name, chan_comp(swap.red), chan_comp(swap.green), chan_comp(swap.blue));
    return {std::move(e), wrap ? 0.f : -1.f, 256.f};
  }
  ByteArg texture(size_t idx, const TevStage& stage, bool wantAlpha, bool alpha) {
    if (!tev_stage_texture_dependency(config, static_cast<u32>(idx)).canSampleTexture) {
      return byte_const(config.numTexGens == 0 ? 0.f : 255.f);
    }
    const auto& swap = config.tevSwapTable[stage.tevSwapTex];
    const auto name = tex(idx);
    return {wantAlpha ? splat(fmt::format("{}.{}", name, chan_comp(swap.alpha)), alpha)
                      : fmt::format("{}.{}{}{}", name, chan_comp(swap.red), chan_comp(swap.green), chan_comp(swap.blue))};
  }
  // The round keeps the shader compiler from joining this multiply with a later one, which would change the last bit.
  static ByteArg konst(std::string e) {
    if (e == "0.0" || e == "vec3f(0.0)") return byte_const(0.f);
    if (e == "1.0" || e == "vec3f(1.0)") return byte_const(255.f);
    return {fmt::format("round({} * 255.0)", e)};
  }
  ByteArg color(GXTevColorArg arg, size_t idx, const TevStage& stage, bool wrap) {
    switch (arg) {
    case GX_CC_CPREV: return reg(0, false, false, wrap);
    case GX_CC_APREV: return reg(0, true, false, wrap);
    case GX_CC_C0: return reg(1, false, false, wrap);
    case GX_CC_A0: return reg(1, true, false, wrap);
    case GX_CC_C1: return reg(2, false, false, wrap);
    case GX_CC_A1: return reg(2, true, false, wrap);
    case GX_CC_C2: return reg(3, false, false, wrap);
    case GX_CC_A2: return reg(3, true, false, wrap);
    case GX_CC_TEXC: return texture(idx, stage, false, false);
    case GX_CC_TEXA: return texture(idx, stage, true, false);
    case GX_CC_RASC: return channel(idx, stage, false, false, wrap);
    case GX_CC_RASA: return channel(idx, stage, true, false, wrap);
    case GX_CC_ONE: return byte_const(255.f);
    case GX_CC_HALF: return byte_const(128.f);
    case GX_CC_KONST:
      if (underlying(stage.kcSel) < 8) return fraction(8 - static_cast<int>(underlying(stage.kcSel)));
      return konst(color_arg_reg(arg, idx, config, stage));
    default: return byte_const(0.f);
    }
  }
  ByteArg alpha(GXTevAlphaArg arg, size_t idx, const TevStage& stage, bool wrap) {
    switch (arg) {
    case GX_CA_APREV: return reg(0, true, true, wrap);
    case GX_CA_A0: return reg(1, true, true, wrap);
    case GX_CA_A1: return reg(2, true, true, wrap);
    case GX_CA_A2: return reg(3, true, true, wrap);
    case GX_CA_TEXA: return texture(idx, stage, true, true);
    case GX_CA_RASA: return channel(idx, stage, true, true, wrap);
    case GX_CA_KONST:
      if (underlying(stage.kaSel) < 8) return fraction(8 - static_cast<int>(underlying(stage.kaSel)));
      return konst(alpha_arg_reg(arg, idx, config, stage));
    default: return byte_const(0.f);
    }
  }
  static ByteArg combine(const TevOp& op, const ByteArg& a, const ByteArg& b, const ByteArg& c, const ByteArg& d) {
    const bool sub = op.op == GX_TEV_SUB;
    const bool half = op.scale == GX_CS_DIVIDE_2;
    const float s = op.scale == GX_CS_SCALE_2 ? 2.f : op.scale == GX_CS_SCALE_4 ? 4.f : 1.f;
    const float bias = op.bias == GX_TB_ADDHALF ? 128.f : op.bias == GX_TB_SUBHALF ? -128.f : 0.f;
    const auto times = [](const ByteArg& x, float k) {
      if (x.lo == x.hi) return byte_const(x.lo * k);
      return k == 1.f ? x : ByteArg{fmt::format("({} * {:.1f})", x.expr, k), x.lo * k, x.hi * k};
    };
    // (a * 256 + (b - a) * (c + c / 128) + rounding) / 256, all exact below 2^24.
    ByteArg lerp;
    if (c.is(0.f) || a.expr == b.expr) {
      lerp = times(a, s);
    } else if (c.is(255.f)) {
      lerp = times(b, s);
    } else {
      const std::string cc = c.lo == c.hi ? fmt::format("{:.1f}", c.lo + std::floor(c.lo / 128.f))
                                          : fmt::format("({0} + floor({0} / 128.0))", c.expr);
      const std::string mul = a.is(0.f)   ? fmt::format("{} * {}", b.expr, cc)
                              : b.is(0.f) ? fmt::format("{} * (256.0 - {})", a.expr, cc)
                                          : fmt::format("({0} * 256.0 + ({1} - {0}) * {2})", a.expr, b.expr, cc);
      lerp.expr = half ? fmt::format("floor({} * {})", mul, 1.f / 256.f)
                       : fmt::format("floor({} * {} + {})", mul, s / 256.f, sub ? 127.f / 256.f : 0.5f);
      const float over = c.hi > 255.f ? 2.f : 0.f;
      lerp.lo = (std::min(a.lo, b.lo) - over) * s;
      lerp.hi = (std::max(a.hi, b.hi) + over) * s;
    }
    ByteArg base;
    if (d.lo == d.hi) {
      base = byte_const((d.lo + bias) * s);
    } else if (bias == 0.f) {
      base = times(d, s);
    } else {
      base = times({fmt::format("({} + {:.1f})", d.expr, bias), d.lo + bias, d.hi + bias}, s);
    }
    ByteArg r;
    if (lerp.lo == lerp.hi && base.lo == base.hi) {
      r = byte_const(sub ? base.lo - lerp.lo : base.lo + lerp.lo);
    } else if (lerp.is(0.f)) {
      r = base;
    } else if (!sub && base.is(0.f)) {
      r = lerp;
    } else {
      r = sub ? ByteArg{fmt::format("({} - {})", base.expr, lerp.expr), base.lo - lerp.hi, base.hi - lerp.lo}
              : ByteArg{fmt::format("({} + {})", base.expr, lerp.expr), base.lo + lerp.lo, base.hi + lerp.hi};
    }
    if (half) {
      r = r.lo == r.hi ? byte_const(std::floor(r.lo * 0.5f))
                       : ByteArg{fmt::format("floor({} * 0.5)", r.expr), std::floor(r.lo * 0.5f), std::floor(r.hi * 0.5f)};
    }
    const float lo = op.clamp ? 0.f : -1024.f, hi = op.clamp ? 255.f : 1023.f;
    if (r.lo == r.hi) return byte_const(std::clamp(r.lo, lo, hi));
    if (r.lo < lo || r.hi > hi) {
      if (r.lo >= lo) r.expr = fmt::format("min({}, VEC({:.1f}))", r.expr, hi);
      else if (r.hi <= hi) r.expr = fmt::format("max({}, VEC({:.1f}))", r.expr, lo);
      else r.expr = fmt::format("clamp({}, VEC({:.1f}), VEC({:.1f}))", r.expr, lo, hi);
      r.lo = std::clamp(r.lo, lo, hi);
      r.hi = std::clamp(r.hi, lo, hi);
    }
    return r;
  }
  void store(size_t idx, u32 r, bool alpha, ByteArg v) {
    const auto type = alpha ? "f32"sv : "vec3f"sv;
    for (size_t at; (at = v.expr.find("VEC(")) != std::string::npos;) v.expr.replace(at, 3, type);
    if (v.lo != v.hi) {
      const auto name = fmt::format("{}{}", alpha ? "sa" : "sc", idx);
      out += fmt::format("\n    let {} = {};", name, alpha || v.expr.starts_with("vec3f(") ? v.expr : fmt::format("vec3f({})", v.expr));
      v.expr = name;
    }
    regs[r].v[alpha] = std::move(v);
    regs[r].fromStage[alpha] = true;
  }
  [[nodiscard]] bool unit(u32 r, bool alpha) const { return regs[r].v[alpha].lo >= 0.f && regs[r].v[alpha].hi <= 255.f; }
  // The float the original combiner left in the register: clamping it there keeps its exact bits.
  [[nodiscard]] std::string as_float(u32 r, bool alpha) const {
    const auto type = alpha ? "f32"sv : "vec3f"sv;
    const auto e = splat(regs[r].v[alpha].expr, alpha);
    return unit(r, alpha) ? fmt::format("clamp({0} / 255.0, {1}(0.0), {1}(1.0))", e, type)
                          : fmt::format("clamp({0} / 255.0, {1}(-1024.0 / 255.0), {1}(1023.0 / 255.0))", e, type);
  }
};

wgpu::ShaderModule build_shader(const ShaderConfig& config) noexcept {
'''),
    ('''  static std::array regName{"prev"sv, "tevreg0"sv, "tevreg1"sv, "tevreg2"sv};
  for (u32 idx = 0; idx < config.tevStageCount; ++idx) {
''', '''  static std::array regName{"prev"sv, "tevreg0"sv, "tevreg1"sv, "tevreg2"sv};
  // Compare stages pass filtered values on unrounded, so shaders that use one keep the original text.
  bool byteTev = true;
  for (u32 idx = 0; idx < config.tevStageCount; ++idx) {
    byteTev = byteTev && !tev_is_compare(config.tevStages[idx].colorOp.op) && !tev_is_compare(config.tevStages[idx].alphaOp.op);
  }
  std::string byteAlpha;
  bool byteUnit = false;
  if (byteTev) {
    ByteTev tev{config, fragmentFn};
    const auto loads = info.loadsTevRegRgb | info.loadsTevRegAlpha;
    for (u32 r = 0; r < regName.size(); ++r) {
      if (!loads.test(r)) continue;
      fragmentFn += fmt::format("\\n    let ic{0} = round({1}.rgb * 255.0);\\n    let ia{0} = round({1}.a * 255.0);", r, regName[r]);
      tev.regs[r].v[0] = {fmt::format("ic{}", r), -1024.f, 1023.f};
      tev.regs[r].v[1] = {fmt::format("ia{}", r), -1024.f, 1023.f};
    }
    for (u32 idx = 0; idx < config.tevStageCount; ++idx) {
      const auto& stage = config.tevStages[idx];
      fragmentFn += fmt::format("\\n    // TEV stage {}", idx);
      const auto ca = tev.color(stage.colorPass.a, idx, stage, true), cb = tev.color(stage.colorPass.b, idx, stage, true),
                 cc = tev.color(stage.colorPass.c, idx, stage, true), cd = tev.color(stage.colorPass.d, idx, stage, false);
      tev.store(idx, stage.colorOp.outReg, false, ByteTev::combine(stage.colorOp, ca, cb, cc, cd));
      const auto aa = tev.alpha(stage.alphaPass.a, idx, stage, true), ab = tev.alpha(stage.alphaPass.b, idx, stage, true),
                 ac = tev.alpha(stage.alphaPass.c, idx, stage, true), ad = tev.alpha(stage.alphaPass.d, idx, stage, false);
      tev.store(idx, stage.alphaOp.outReg, true, ByteTev::combine(stage.alphaOp, aa, ab, ac, ad));
    }
    const auto& last = config.tevStages[config.tevStageCount - 1];
    const u32 rc = last.colorOp.outReg, ra = last.alphaOp.outReg;
    fragmentFn += fmt::format("\\n    prev = vec4f({}, {});", tev.as_float(rc, false), tev.as_float(ra, true));
    byteUnit = tev.unit(rc, false) && tev.unit(ra, true);
    if (tev.unit(ra, true)) byteAlpha = tev.regs[ra].v[1].expr;
  }
  for (u32 idx = 0; idx < config.tevStageCount && !byteTev; ++idx) {
'''),
    ('''  {
    const auto& lastStage = config.tevStages[config.tevStageCount - 1];
    if (lastStage.colorOp.outReg != 0) {
''', '''  if (!byteTev) {
    const auto& lastStage = config.tevStages[config.tevStageCount - 1];
    if (lastStage.colorOp.outReg != 0) {
'''),
    ('  fragmentFn += "\\n    prev = tev_overflow_vec4f(prev);";\n',
     '''  // Below 256 the wrap takes nothing away; the multiply, limit and divide keep its exact bits.
  fragmentFn += byteUnit ? "\\n    prev = min(prev * 255.0, vec4f(256.0)) / 255.0;" : "\\n    prev = tev_overflow_vec4f(prev);";
'''),
    ('''      fragmentFn += "\\n    // Alpha compare"
                    "\\n    let alphaCompare = u32(round(clamp(prev.a, 0.0, 1.0) * 255.0));";
      fragmentFn += fmt::format("\\n    if ({}) {{ discard; }}", discard.expr);
''', '''      if (byteAlpha.empty()) {
        fragmentFn += "\\n    // Alpha compare"
                      "\\n    let alphaCompare = u32(round(clamp(prev.a, 0.0, 1.0) * 255.0));";
        fragmentFn += fmt::format("\\n    if ({}) {{ discard; }}", discard.expr);
      } else {
        std::string test = discard.expr; // the same test on the whole number the float already holds
        for (size_t at = 1; at < test.size(); ++at) {
          if (test[at] == 'u' && test[at - 1] >= '0' && test[at - 1] <= '9') test.replace(at, 1, ".0");
        }
        fragmentFn += fmt::format("\\n    // Alpha compare\\n    let alphaCompare: f32 = {};\\n    if ({}) {{ discard; }}",
                                  byteAlpha, test);
      }
'''),
    ("fn tev_s24_fixed_vec2i(in: vec2i) -> vec2i {{\n",
     '''fn tev_wrap_byte_vec4f(in: vec4f) -> vec4f {{
  let byte_space = in * 255.0;
  return round(byte_space - floor(byte_space / 256.0) * 256.0);
}}

fn tev_wrap_wide_f32(in: f32) -> f32 {{
  let byte_space = clamp(in / 255.0, -1024.0 / 255.0, 1023.0 / 255.0) * 255.0;
  return round(byte_space - floor(byte_space / 256.0) * 256.0);
}}

fn tev_wrap_wide_vec3f(in: vec3f) -> vec3f {{
  let byte_space = clamp(in / 255.0, vec3f(-1024.0 / 255.0), vec3f(1023.0 / 255.0)) * 255.0;
  return round(byte_space - floor(byte_space / 256.0) * 256.0);
}}

fn tev_s24_fixed_vec2i(in: vec2i) -> vec2i {{
'''),
    # ---- 7: projected coordinates ----
    ('''          "\\n    var tex{0}_uv = in.tex{0}_uvw.xy;"
          "\\n    if (in.tex{0}_uvw.z != 0.0) {{"
          "\\n      tex{0}_uv = in.tex{0}_uvw.xy / in.tex{0}_uvw.z;"
          "\\n    }}",
''', '''          "\\n    let tex{0}_uv = in.tex{0}_uvw.xy * select(1.0, 1.0 / in.tex{0}_uvw.z, in.tex{0}_uvw.z != 0.0);",
'''),
    # ---- 8 and 9: vertex loading ----
    ('''  return ((v & 0x000000FFu) << 24u) |
         ((v & 0x0000FF00u) << 8u) |
         ((v & 0x00FF0000u) >> 8u) |
         ((v & 0xFF000000u) >> 24u);
''', '''  let pairs = ((v & 0x00FF00FFu) << 8u) + ((v >> 8u) & 0x00FF00FFu);
  return (pairs << 16u) + (pairs >> 16u);
'''),
    ('''  let lo = p[word_idx];
  if (sub == 0u) {{
    return lo;
  }}
  let hi = p[word_idx + 1u];
  let shift = sub * 8u;
  return (lo >> shift) | (hi << (32u - shift));
}}
''', '''  let shift = sub * 8u;
  // The word that holds the last byte: the same one again when the address is aligned.
  return join_words(p[word_idx], p[(byte_off + 3u) >> 2u], shift);
}}

// 32 bits that start "shift" bits into lo. When shift is 0, hi adds nothing.
fn join_words(lo: u32, hi: u32, shift: u32) -> u32 {{
  return (lo >> shift) + ((hi << (31u - shift)) << 1u);
}}
'''),
    ('''  let word = p[word_idx];
  if (sub <= 2u) {{
    return bswap16(extractBits(word, sub * 8u, 16u), le);
  }}
  let next = p[word_idx + 1u];
  let raw = extractBits(word, 24u, 8u) | (extractBits(next, 0u, 8u) << 8u);
  return bswap16(raw, le);
''', '''  let raw = join_words(p[word_idx], p[(byte_off + 1u) >> 2u], sub * 8u);
  return bswap16(raw & 0xFFFFu, le);
'''),
    ('''  let word = p[word_idx];
  if (sub <= 2u) {{
    let shift = sub * 8u;
    return vec2u(
      extractBits(word, shift + 0u, 8u),
      extractBits(word, shift + 8u, 8u),
    );
  }}
  let next = p[word_idx + 1u];
  return vec2u(
    extractBits(word, 24u, 8u),
    extractBits(next, 0u, 8u),
  );
''', '''  let raw = join_words(p[word_idx], p[(byte_off + 1u) >> 2u], sub * 8u);
  return vec2u(raw & 0xFFu, (raw >> 8u) & 0xFFu);
'''),
    ('''  return vec2u(
    load_u16(p, byte_off + 0u, le),
    load_u16(p, byte_off + 2u, le),
  );
''', '''  let v = load_u32(p, byte_off, le);
  return select(vec2u(v >> 16u, v & 0xFFFFu), vec2u(v & 0xFFFFu, v >> 16u), le);
'''),
    ('''  return vec3u(
    load_u16(p, byte_off + 0u, le),
    load_u16(p, byte_off + 2u, le),
    load_u16(p, byte_off + 4u, le),
  );
''', '''  let i = byte_off >> 2u;
  let shift = (byte_off & 3u) * 8u;
  let w1 = p[(byte_off + 3u) >> 2u];
  let v = bswap32(join_words(p[i], w1, shift), le);
  let z = bswap16(join_words(p[(byte_off + 4u) >> 2u], p[(byte_off + 5u) >> 2u], shift) & 0xFFFFu, le);
  return vec3u(select(vec2u(v >> 16u, v & 0xFFFFu), vec2u(v & 0xFFFFu, v >> 16u), le), z);
'''),
    ('''  return vec4u(
    load_u16(p, byte_off + 0u, le),
    load_u16(p, byte_off + 2u, le),
    load_u16(p, byte_off + 4u, le),
    load_u16(p, byte_off + 6u, le),
  );
''', '''  return vec4u(raw_fetch_u16_2(p, byte_off, le), raw_fetch_u16_2(p, byte_off + 4u, le));
'''),
    ('''  return vec2f(
    load_f32(p, byte_off + 0u, le),
    load_f32(p, byte_off + 4u, le),
  );
''', '''  let i = byte_off >> 2u;
  let shift = (byte_off & 3u) * 8u;
  let w1 = p[i + 1u];
  return bitcast<vec2f>(vec2u(bswap32(join_words(p[i], w1, shift), le),
                              bswap32(join_words(w1, p[(byte_off + 7u) >> 2u], shift), le)));
'''),
    ('''  return vec3f(
    load_f32(p, byte_off + 0u, le),
    load_f32(p, byte_off + 4u, le),
    load_f32(p, byte_off + 8u, le),
  );
''', '''  let i = byte_off >> 2u;
  let shift = (byte_off & 3u) * 8u;
  let w1 = p[i + 1u];
  let w2 = p[i + 2u];
  return bitcast<vec3f>(vec3u(bswap32(join_words(p[i], w1, shift), le),
                              bswap32(join_words(w1, w2, shift), le),
                              bswap32(join_words(w2, p[(byte_off + 11u) >> 2u], shift), le)));
'''),
    # ---- 10: lights ----
    ('''      for (var i = 0u; i < {1}u; i++) {{
          if ((ubuf.lightState{0}{9} & (1u << i)) == 0u) {{ continue; }}
''', '''      for (var on = ubuf.lightState{0}{9} & ((1u << {1}u) - 1u); on != 0u; on = on & (on - 1u)) {{
          let i = firstTrailingBit(on);
'''),
]
