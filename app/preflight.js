// 仓颉字幕 · 生成前资源预检（纯逻辑模块，不加载任何模型）
'use strict';

const ASR_FILES = {
  'faster-whisper-large-v3-turbo': 'asr/faster-whisper-large-v3-turbo/model.bin',
  'faster-whisper-large-v3': 'asr/faster-whisper-large-v3/model.bin',
  'kotoba-whisper-v2.0-faster': 'asr/kotoba-whisper-v2.0-faster/model.bin',
};
const MT_FILES = {
  'Hy-MT3-7B-Q4_K_M': 'translation/Hy-MT3-7B-GGUF/Hy-MT3-7B-Q4_K_M.gguf',
  'Hy-MT3-7B-Q8_0': 'translation/Hy-MT3-7B-GGUF/Hy-MT3-7B-Q8_0.gguf',
  'Hy-MT3-1.8B-Q8_0': 'translation/Hy-MT3-1.8B-GGUF/Hy-MT3-1.8B-Q8_0.gguf',
};
const REVIEW_FILE = 'translation/Qwen3-8B-heretic-GGUF/Qwen3-8B-heretic-Q4_K_M.gguf';

const round2 = n => Math.round((Number(n) || 0) * 100) / 100;
const num = (v, fallback = 0) => Number.isFinite(Number(v)) ? Number(v) : fallback;

function safetyVram(base) { return Math.max(0.75, base * 0.12); }
function safetyRam(base) { return Math.max(0.60, base * 0.18); }

/** 与 core/resources.py 的并行选路口径保持一致：先按“显存/内存峰值+安全余量”算安全并行数，
 * 只有连串行单路都无法容纳时才判定环境不足；能安全降档时不误报为“必须终止生成”。 */
function stageRamBase(stage, workers, modelGb) {
  if (stage === 'asr') return 1.4 + 0.55 * workers + modelGb * 0.25;
  if (stage === 'translate') return 1.4 + 1.1 * workers + modelGb * 0.20;
  if (stage === 'review') return 1.4 + 0.9 * workers + modelGb * 0.20;
  return 1.4 + 0.9 * workers + modelGb * 0.20;
}
function safeWorkers(stage, perVram, modelGb, requested, freeVram, freeRam, gpuOk, ramOk) {
  if (requested <= 1) return 1;
  if (!gpuOk || !ramOk) return 1; // 无法确认显存/内存时保守使用串行
  for (let w = requested; w >= 1; w--) {
    const totalVram = w * perVram;
    const needVram = totalVram + safetyVram(totalVram);
    const baseRam = stageRamBase(stage, w, modelGb);
    const needRam = baseRam + safetyRam(baseRam);
    if (needVram <= freeVram + 1e-9 && needRam <= freeRam + 1e-9) return w;
  }
  return 1;
}

function evaluatePreflight(input) {
  input = input || {};
  const preset = input.preset || {};
  const fastMode = !!input.fastMode;
  const gpu = input.gpu || { available: false };
  const ram = input.ram || { available: false };
  const sizes = input.sizes || {};
  const optimizeOn = fastMode ? false : preset.optimizeText !== false;
  let asrModel = fastMode ? 'faster-whisper-large-v3-turbo' : String(preset.asrModel || 'kotoba-whisper-v2.0-faster');
  if (!ASR_FILES[asrModel]) asrModel = 'kotoba-whisper-v2.0-faster';
  let mtModel = fastMode ? 'Hy-MT3-1.8B-Q8_0' : String(preset.mtModel || 'Hy-MT3-7B-Q4_K_M');
  if (!MT_FILES[mtModel]) mtModel = 'Hy-MT3-7B-Q4_K_M';
  const requestedRaw = fastMode ? 4 : (preset.parallelEnabled ? Math.max(1, Math.min(4, parseInt(preset.parallelWorkers, 10) || 1)) : 1);
  const parallelRequested = Number.isFinite(requestedRaw) ? requestedRaw : 1;
  const asrGb = num(sizes.asr && sizes.asr[asrModel], 0);
  const mtGb = num(sizes.mt && sizes.mt[mtModel], 0);
  const reviewGb = num(sizes.reviewerGb, 0);
  const gpuOk = !!(gpu && gpu.available && Number.isFinite(Number(gpu.freeGb)));
  const freeVram = gpuOk ? Math.max(0, Number(gpu.freeGb)) : 0;
  const ramOk = !!(ram && ram.available && Number.isFinite(Number(ram.freeGb)));
  const freeRam = ramOk ? Math.max(0, Number(ram.freeGb)) : 0;

  const stages = [];
  const asrPerVram = asrGb > 0 ? asrGb + 1.0 : 0;
  const asrWorkers = asrGb > 0 ? safeWorkers('asr', asrPerVram, asrGb, parallelRequested, freeVram, freeRam, gpuOk, ramOk) : 1;
  if (asrGb > 0) {
    const baseVram = asrPerVram * asrWorkers;
    const baseRam = stageRamBase('asr', asrWorkers, asrGb);
    stages.push({
      key: 'asr', label: '语音识别', model: asrModel, modelGb: round2(asrGb), workers: asrWorkers,
      vramGb: round2(baseVram + safetyVram(baseVram)), ramGb: round2(baseRam + safetyRam(baseRam)),
      baseVramGb: round2(baseVram), safetyVramGb: round2(safetyVram(baseVram)),
    });
  }
  const mtPerVram = mtGb > 0 ? mtGb + 1.55 : 0;
  const mtWorkers = mtGb > 0 ? (optimizeOn ? safeWorkers('translate', mtPerVram, mtGb, parallelRequested, freeVram, freeRam, gpuOk, ramOk) : 1) : 1;
  if (mtGb > 0) {
    const baseVram = mtPerVram * mtWorkers;
    const baseRam = stageRamBase('translate', mtWorkers, mtGb);
    stages.push({
      key: 'translate', label: optimizeOn ? '翻译 / 台词优化' : '翻译', model: mtModel, modelGb: round2(mtGb), workers: mtWorkers,
      vramGb: round2(baseVram + safetyVram(baseVram)), ramGb: round2(baseRam + safetyRam(baseRam)),
      baseVramGb: round2(baseVram), safetyVramGb: round2(safetyVram(baseVram)),
    });
  }
  if (optimizeOn && reviewGb > 0) {
    const reviewPerVram = reviewGb + 1.10;
    const reviewWorkers = safeWorkers('review', reviewPerVram, reviewGb, parallelRequested, freeVram, freeRam, gpuOk, ramOk);
    const baseVram = reviewPerVram * reviewWorkers;
    const baseRam = stageRamBase('review', reviewWorkers, reviewGb);
    stages.push({
      key: 'review', label: '独立审校', model: 'Qwen3-8B-Heretic Q4_K_M', modelGb: round2(reviewGb), workers: reviewWorkers,
      vramGb: round2(baseVram + safetyVram(baseVram)), ramGb: round2(baseRam + safetyRam(baseRam)),
      baseVramGb: round2(baseVram), safetyVramGb: round2(safetyVram(baseVram)),
    });
  }
  const peakVramStage = stages.reduce((a, s) => (!a || s.vramGb > a.vramGb ? s : a), null);
  const peakRamStage = stages.reduce((a, s) => (!a || s.ramGb > a.ramGb ? s : a), null);
  const requiredVram = round2(peakVramStage ? peakVramStage.vramGb : 0);
  const requiredRam = round2(peakRamStage ? peakRamStage.ramGb : 0);

  const issues = [];
  if (!gpuOk) {
    issues.push({ type: 'gpu', message: '未检测到可用的 NVIDIA 显卡或显卡驱动异常' + (gpu && gpu.error ? `（${gpu.error}）` : '') + '。当前语音识别与本地模型依赖 CUDA，已终止生成。' });
  }
  if (asrGb <= 0) issues.push({ type: 'model', message: `找不到或无法读取识别模型文件：${asrModel}` });
  if (mtGb <= 0) issues.push({ type: 'model', message: `找不到或无法读取翻译模型文件：${mtModel}` });
  if (gpuOk && requiredVram > 0 && requiredVram > freeVram + 0.001) {
    const ws = peakVramStage && peakVramStage.workers > 1 ? ` ×${peakVramStage.workers}` : '';
    issues.push({ type: 'vram', message: `显存不足，存在爆显存风险：当前可用约 ${freeVram.toFixed(1)} GB，预计最低需要约 ${requiredVram.toFixed(1)} GB（峰值阶段：${peakVramStage.label}${ws}，已含约 ${peakVramStage.safetyVramGb.toFixed(1)} GB 安全余量），缺口约 ${Math.max(0, requiredVram - freeVram).toFixed(1)} GB。` });
  }
  if (!ramOk) {
    issues.push({ type: 'ram', message: '无法读取系统可用内存，无法确认内存安全，已终止生成。' });
  } else if (requiredRam > 0 && requiredRam > freeRam + 0.001) {
    const ws = peakRamStage && peakRamStage.workers > 1 ? ` ×${peakRamStage.workers}` : '';
    issues.push({ type: 'ram', message: `系统内存不足，存在爆内存风险：当前可用约 ${freeRam.toFixed(1)} GB，预计最低需要约 ${requiredRam.toFixed(1)} GB（峰值阶段：${peakRamStage.label}${ws}，已含安全余量），缺口约 ${Math.max(0, requiredRam - freeRam).toFixed(1)} GB。` });
  }
  return {
    ok: issues.length === 0,
    generatedAt: Date.now(),
    issues,
    preset: { asrModel, mtModel, optimizeText: optimizeOn, parallelRequested, fastMode },
    available: {
      gpu: gpuOk ? { available: true, name: gpu.name || 'NVIDIA GPU', totalGb: round2(gpu.totalGb), usedGb: round2(gpu.usedGb), freeGb: round2(gpu.freeGb) } : { available: false, error: gpu && gpu.error || '' },
      vramGb: gpuOk ? round2(freeVram) : null,
      ramGb: ramOk ? round2(freeRam) : null,
      ramTotalGb: ramOk ? round2(ram.totalGb) : null,
    },
    required: { vramGb: requiredVram, ramGb: requiredRam },
    peakStages: { vram: peakVramStage ? peakVramStage.key : '', ram: peakRamStage ? peakRamStage.key : '' },
    stages,
  };
}

module.exports = { evaluatePreflight, ASR_FILES, MT_FILES, REVIEW_FILE };
