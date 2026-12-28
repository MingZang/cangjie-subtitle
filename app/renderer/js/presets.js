// 仓颉字幕 · 预设模型与常量
export const STORAGE_KEY = 'cangjie.subtitle.state.v1';

export const MODEL_OPTIONS = {
  asr: [
    { id: 'faster-whisper-large-v3-turbo', label: 'Whisper Large v3 Turbo', selectLabel: 'Whisper Large v3 Turbo · 均衡快速（多语种）', hint: '多语种语音识别 · 均衡快速版：速度与准确度平衡，适合大多数视频；支持词级时间戳，显存约 1.5GB。快速模式默认使用', size: '1.51 GB' },
    { id: 'faster-whisper-large-v3', label: 'Whisper Large v3', selectLabel: 'Whisper Large v3 · 高精度（多语种，较慢）', hint: '多语种语音识别 · 完整高精度版：识别更细致，但比 Turbo 慢；支持词级时间戳，显存约 2.9GB，适合难度较高的素材', size: '2.88 GB' },
    { id: 'kotoba-whisper-v2.0-faster', label: 'Kotoba Whisper v2.0', selectLabel: 'Kotoba Whisper v2.0 · 日语专用（无词级时间）', hint: '日语专用语音识别 · 针对日语优化；无词级时间戳，需用 VAD 与 large-v3 辅助对齐和补漏，流程较慢但日语稳定；显存约 1.4GB', size: '1.41 GB' },
  ],
  mt: [
    { id: 'Hy-MT3-7B-Q4_K_M', label: '混元 Hy-MT3 7B', selectLabel: '混元 Hy-MT3 7B · Q4_K_M（均衡）', hint: '多语种机器翻译 · 均衡版（Q4_K_M，4bit 量化）：速度和准确度平衡，显存约 4.8GB，推荐默认使用', size: '4.79 GB' },
    { id: 'Hy-MT3-7B-Q8_0', label: '混元 Hy-MT3 7B', selectLabel: '混元 Hy-MT3 7B · Q8_0（高精度）', hint: '多语种机器翻译 · 高精度版（Q8_0，8bit 量化）：日译中更准、漏译更少，显存约 8.1GB，速度较慢', size: '8.13 GB' },
    { id: 'Hy-MT3-1.8B-Q8_0', label: '混元 Hy-MT3 1.8B', selectLabel: '混元 Hy-MT3 1.8B · Q8_0（极速）', hint: '多语种机器翻译 · 轻量极速版（Q8_0，1.8B 小模型）：显存约 1.8GB，速度最快，但准确度低于 7B', size: '1.78 GB' },
  ],
};

export const STYLE_OPTIONS = [
  { id: 'natural', label: '自然口语', hint: '像真人说话，轻松顺口' },
  { id: 'faithful', label: '忠实原文', hint: '尽量贴近原文句子结构' },
  { id: 'concise', label: '简洁精炼', hint: '压缩表达，适合快语速' },
];

// 静态兜底列表；实际下拉列表从主进程 fonts:list 动态读取（含设置里安装的自定义字体）
export const FONT_OPTIONS = [
  { id: 'Noto Sans SC', label: '思源黑体', hint: '清晰现代 · 默认' },
  { id: 'Noto Serif SC', label: '思源宋体', hint: '典雅书卷 · 旁白' },
  { id: 'LXGW WenKai', label: '霞鹜文楷', hint: '手写楷体 · 温柔' },
  { id: 'Smiley Sans Oblique', label: '得意黑', hint: '现代斜体 · 有活力' },
  { id: 'ZCOOL XiaoWei', label: '站酷小薇', hint: '文艺宋体 · 书卷气' },
  { id: 'ZCOOL QingKe HuangYou', label: '站酷庆科黄油体', hint: '圆润俏皮 · 活泼' },
  { id: 'Ma Shan Zheng', label: '马善政楷书', hint: '毛笔楷书 · 国风' },
  { id: 'Microsoft YaHei', label: '微软雅黑', hint: 'Windows 系统自带' },
];

// 导出字幕字体：独立于编辑器预览用的「字幕字体」，用于让分享出去的 ASS 选择对方电脑常见的字体
export const EXPORT_FONT_OPTIONS = [
  { id: '', label: '跟随字幕字体（默认）', hint: '与预设的「字幕字体」一致，编辑器预览与导出使用同一字体。' },
  { id: 'Microsoft YaHei', label: '微软雅黑（Windows 常见）', hint: 'Windows 电脑通常自带；分享字幕时优先选择，对方一般无需额外安装。' },
  { id: 'SimHei', label: '黑体 SimHei（Windows 常见）', hint: 'Windows 常见中文字体；兼容性好，适合分享字幕。' },
  { id: 'SimSun', label: '宋体 SimSun（Windows 常见）', hint: 'Windows 常见中文字体；适合分享字幕。' },
  { id: 'Noto Sans SC', label: '思源黑体（软件内置字体）', hint: '观感好，但分享给他人时对方需要安装该字体或使用支持字体回退的播放器。' },
  { id: 'Arial', label: 'Arial（西文通用）', hint: '西文/数字通用字体；中文可能回退到系统字体。' },
];

export const LINE_OPTIONS = [1, 2];

/** 内置默认预设：永远只读（冻结），不随存储写入修改 */
export const DEFAULT_PRESET = Object.freeze({
  id: 'default',
  name: '默认预设',
  locked: true,
  note: '内置 · 只读',
  // 默认值取自用户在发布版中保存的“默认预设”参数
  asrModel: 'kotoba-whisper-v2.0-faster',
  mtModel: 'Hy-MT3-7B-Q4_K_M',
  translateStyle: 'natural',
  contextLines: 6,
  optimizeText: true,
  parallelEnabled: false,
  parallelWorkers: 1,
  maxChars: 16,
  maxLines: 1,
  maxCps: 10,
  minDuration: 1.0,
  leadSeconds: 0,
  font: 'Noto Sans SC',
  exportFont: '',
  fontSize: 44,
  textColor: '#FFFFFF',
  outlineColor: '#1E2A26',
});

/** 内置默认档位：直接出现在预设库/工作台选择菜单中，均可另存为自定义预设。 */
export const BUILTIN_PRESET_TIERS = Object.freeze([
  { ...DEFAULT_PRESET, id: 'default', name: '默认预设', note: '默认预设 · 可编辑', locked: false },
  { ...DEFAULT_PRESET, id: 'builtin-fast', name: '极速省显存', note: '极速 · 低显存', locked: false,
    asrModel: 'faster-whisper-large-v3-turbo', mtModel: 'Hy-MT3-1.8B-Q8_0', contextLines: 4,
    optimizeText: false, parallelEnabled: true, parallelWorkers: 4 },
  { ...DEFAULT_PRESET, id: 'builtin-balanced', name: '均衡推荐', note: '均衡 · 推荐', locked: false,
    asrModel: 'faster-whisper-large-v3-turbo', mtModel: 'Hy-MT3-7B-Q4_K_M', contextLines: 6,
    optimizeText: true, parallelEnabled: true, parallelWorkers: 4 },
  { ...DEFAULT_PRESET, id: 'builtin-high', name: '高精度', note: '高精度 · Large-v3', locked: false,
    asrModel: 'faster-whisper-large-v3', mtModel: 'Hy-MT3-7B-Q4_K_M', contextLines: 6,
    optimizeText: true, parallelEnabled: true, parallelWorkers: 4 },
  { ...DEFAULT_PRESET, id: 'builtin-max', name: '极致质量', note: '极致 · Large-v3 + Q8', locked: false,
    asrModel: 'faster-whisper-large-v3', mtModel: 'Hy-MT3-7B-Q8_0', contextLines: 8,
    optimizeText: true, parallelEnabled: true, parallelWorkers: 4 },
]);

export const PRESET_NUMERIC_RANGES = {
  contextLines: { min: 0, max: 12, step: 1, unit: '句' },
  maxChars: { min: 10, max: 24, step: 1, unit: '字' },
  maxCps: { min: 5, max: 10, step: 0.5, unit: '字/秒' },
  minDuration: { min: 1.0, max: 2, step: 0.1, unit: 's' },
  leadSeconds: { min: 0, max: 5, step: 0.05, unit: 's' },
  fontSize: { min: 28, max: 72, step: 1, unit: 'px' },
};

export const EDITABLE_KEYS = [
  'name', 'asrModel', 'mtModel', 'translateStyle', 'contextLines', 'optimizeText', 'parallelEnabled', 'parallelWorkers', 'maxChars', 'maxLines', 'maxCps',
  'minDuration', 'leadSeconds', 'font', 'exportFont', 'fontSize', 'textColor', 'outlineColor',
];

export function normalizeParallelWorkers(rawWorkers, parallelEnabled) {
  if (rawWorkers === 'auto' || String(rawWorkers).toLowerCase() === 'auto') return 4;
  let n = Math.round(Number(rawWorkers));
  if (!Number.isFinite(n)) n = 1;
  n = Math.max(1, Math.min(4, n));
  // 旧版“关闭并行”的预设保持串行行为；新版 1/2/3 路与自动(4)直接按数字保存。
  if (parallelEnabled === false) return 1;
  return n;
}

export function clonePreset(p) {
  return {
    id: p.id, name: p.name, locked: false, note: '自定义',
    asrModel: p.asrModel, mtModel: p.mtModel, translateStyle: p.translateStyle,
    contextLines: p.contextLines, optimizeText: p.optimizeText !== false, parallelEnabled: normalizeParallelWorkers(p.parallelWorkers, p.parallelEnabled) > 1, parallelWorkers: normalizeParallelWorkers(p.parallelWorkers, p.parallelEnabled), maxChars: p.maxChars, maxLines: p.maxLines, maxCps: p.maxCps,
    minDuration: p.minDuration, leadSeconds: Number(p.leadSeconds) || 0, font: p.font, exportFont: p.exportFont || '', fontSize: p.fontSize, textColor: p.textColor, outlineColor: p.outlineColor,
  };
}

/** 把不可信的本地存储数据规整为合法预设；allowDefault=true 时用于可编辑的默认预设覆盖值 */
export function sanitizeCustomPreset(raw, allowDefault = false) {
  if (!raw || typeof raw !== 'object' || !raw.id) return null;
  const id = String(raw.id);
  if (id === 'default') { if (!allowDefault) return null; }
  else if (!/^[a-zA-Z0-9_-]{3,60}$/.test(id)) return null;
  const base = clonePreset(DEFAULT_PRESET);
  const clean = { ...base, id, locked: false, note: id === 'default' ? '内置默认 · 可编辑' : '自定义', name: String(raw.name || (id === 'default' ? '默认预设' : '未命名预设')).slice(0, 24), updatedAt: Number(raw.updatedAt) || Date.now() };
  const asr = MODEL_OPTIONS.asr.find(o => o.id === raw.asrModel); if (asr) clean.asrModel = asr.id;
  const mt = MODEL_OPTIONS.mt.find(o => o.id === raw.mtModel); if (mt) clean.mtModel = mt.id;
  const st = STYLE_OPTIONS.find(o => o.id === raw.translateStyle); if (st) clean.translateStyle = st.id;
  clean.optimizeText = raw.optimizeText !== false;
  const pw = normalizeParallelWorkers(raw.parallelWorkers, raw.parallelEnabled);
  clean.parallelWorkers = pw;
  clean.parallelEnabled = pw > 1;
  // 字体允许为动态加载的开源字体或用户安装的自定义字体（只做安全字符校验）
  const font = String(raw.font || '').trim();
  if (font && font.length <= 80 && !/[<>{}\\\r\n\t]/.test(font)) clean.font = font;
  if (EXPORT_FONT_OPTIONS.some(o => o.id === String(raw.exportFont || ''))) clean.exportFont = String(raw.exportFont || '');
  for (const [key, r] of Object.entries(PRESET_NUMERIC_RANGES)) {
    const v = Number(raw[key]);
    if (Number.isFinite(v)) clean[key] = Math.min(r.max, Math.max(r.min, Math.round(v / r.step) * r.step));
  }
  if (LINE_OPTIONS.includes(Number(raw.maxLines))) clean.maxLines = Number(raw.maxLines);
  if (/^#[0-9a-fA-F]{6}$/.test(raw.textColor || '')) clean.textColor = raw.textColor.toUpperCase();
  if (/^#[0-9a-fA-F]{6}$/.test(raw.outlineColor || '')) clean.outlineColor = raw.outlineColor.toUpperCase();
  return clean;
}

export function summarizePreset(p) {
  const asr = MODEL_OPTIONS.asr.find(o => o.id === p.asrModel);
  const mt = MODEL_OPTIONS.mt.find(o => o.id === p.mtModel);
  return { asr: asr ? (asr.selectLabel || asr.label) : p.asrModel, mt: mt ? (mt.selectLabel || mt.label) : p.mtModel };
}

export function formatDuration(totalSeconds) {
  if (totalSeconds == null || !Number.isFinite(totalSeconds)) return '时长待解析';
  const s = Math.max(0, Math.round(totalSeconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  if (h > 0) return `${h} 小时 ${String(m).padStart(2, '0')} 分`;
  if (m > 0) return `${m} 分 ${String(sec).padStart(2, '0')} 秒`;
  return `${sec} 秒`;
}

export function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return '—';
  if (bytes >= 1024 ** 4) return `${(bytes / 1024 ** 4).toFixed(2)} TB`;
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function formatClock(totalSeconds) {
  if (totalSeconds == null || !Number.isFinite(totalSeconds)) return '--:--';
  const s = Math.round(totalSeconds);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}` : `${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
}
