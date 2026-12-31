// ==========================================================================
// 仓颉字幕 · 字幕编辑器
// 视频预览（实时同步） + 可缩放时间轨道（气泡拖拽/边缘调时） + 右侧属性面板 + 撤销重做
// ==========================================================================

const FONT_OPTIONS = [
  { id: 'Noto Sans SC', label: '思源黑体' },
  { id: 'Noto Serif SC', label: '思源宋体' },
  { id: 'LXGW WenKai', label: '霞鹜文楷' },
  { id: 'Smiley Sans Oblique', label: '得意黑' },
  { id: 'ZCOOL XiaoWei', label: '站酷小薇' },
  { id: 'ZCOOL QingKe HuangYou', label: '站酷庆科黄油体' },
  { id: 'Ma Shan Zheng', label: '马善政楷书' },
  { id: 'Microsoft YaHei', label: '微软雅黑' },
];
function fallbackFontCss(family) {
  if (family === 'Noto Sans SC') return '"Cangjie Sans", "Microsoft YaHei", sans-serif';
  if (family === 'Noto Serif SC') return '"Cangjie Serif", "Songti SC", serif';
  if (family === 'Microsoft YaHei') return '"Microsoft YaHei", "Cangjie Sans", sans-serif';
  return `"${String(family || '').replace(/["\\]/g, '')}", "Cangjie Sans", "Microsoft YaHei", sans-serif`;
}
const FALLBACK_STYLE = {
  font: 'Noto Sans SC', fontSize: 44, textColor: '#FFFFFF', outlineColor: '#1E2A26', outlineWidth: 3,
  bold: false, italic: false, underline: false, opacity: 1, align: 'center', valign: 'bottom',
  posX: null, posY: null,
  fadeIn: false, fadeInDuration: 0.30, fadeOut: false, fadeOutDuration: 0.30,
};
/** 翻译异常字幕：未翻出 / 翻译长度异常或质检可疑 / 识别异常。 */
export function cueHasTranslationIssue(cue) {
  const f = cue && Array.isArray(cue.flags) ? cue.flags : [];
  return f.includes('untranslated') || f.includes('check') || f.includes('asr_error');
}
export function projectIssueStats(project) {
  const list = (project && Array.isArray(project.cues) ? project.cues : []).filter(cueHasTranslationIssue);
  return { count: list.length, ids: list.map(c => c.id) };
}

const MIN_PPS = 0.02;
const MAX_PPS = 260;
const MIN_CUE_DUR = 0.3;
// 单独修改可锁定的参数组；position 同时涵盖 posX/posY
const STYLE_LOCK_KEYS = ['font', 'fontSize', 'outlineWidth', 'opacity', 'textColor', 'outlineColor', 'bold', 'italic', 'underline', 'align', 'valign', 'position', 'fadeIn', 'fadeInDuration', 'fadeOut', 'fadeOutDuration'];

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const escHtml = (v = '') => String(v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const round3 = v => Math.round(v * 1000) / 1000;

function fmtClock(sec, ms = false) {
  if (!Number.isFinite(sec)) return '--:--';
  const s = Math.max(0, sec);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = Math.floor(s % 60);
  const whole = h > 0 ? `${h}:${String(m).padStart(2, '0')}:${String(ss).padStart(2, '0')}` : `${String(m).padStart(2, '0')}:${String(ss).padStart(2, '0')}`;
  if (!ms) return whole;
  const milli = Math.floor((s - Math.floor(s)) * 1000 + 0.0001);
  return `${whole}.${String(milli).padStart(3, '0')}`;
}

function timecode(sec) {
  const s = Math.max(0, Number(sec) || 0);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = Math.floor(s % 60), ms = Math.round((s - Math.floor(s)) * 1000);
  const base = `${String(m).padStart(2, '0')}:${String(ss).padStart(2, '0')}.${String(ms).padStart(3, '0')}`;
  return h > 0 ? `${h}:${base}` : base;
}

function parseTimecode(text) {
  const raw = String(text || '').trim().replace('：', ':').replace(',', '.').replace('，', '.');
  if (!raw) return null;
  const parts = raw.split(':').map(x => Number(x));
  if (parts.some(v => !Number.isFinite(v) || v < 0)) return null;
  let sec = 0;
  for (const p of parts) sec = sec * 60 + p;
  return Number.isFinite(sec) ? Math.round(sec * 1000) / 1000 : null;
}

function deepClone(obj) { return JSON.parse(JSON.stringify(obj)); }

export class SubtitleEditor {
  constructor(deps) {
    this.api = deps.api;
    this.icon = deps.icon;
    this.toast = deps.toast;
    this.onExported = deps.onExported || (() => {});
    this.onOpenWorkbench = deps.onOpenWorkbench || (() => {});
    this.onRelayout = deps.onRelayout || (() => {});
    this.onImportSubtitle = deps.onImportSubtitle || null;
    this.onCloseProject = deps.onCloseProject || null;
    this.noVideo = false;
    this.mountModal = deps.mountModal || null;
    this.closeModal = deps.closeModal || null;
    this.getFonts = deps.getFonts || (() => FONT_OPTIONS);
    this.fontCss = deps.fontCss || fallbackFontCss;

    this.project = null;
    this.selectedId = null;
    this.selectedIds = new Set(); // 多选集合（单个选中时也包含该条）
    this.editMode = null; // null = 尚未选择；'global' = 统一修改；'single' = 单独修改
    this.view = { start: 0, pps: 40 };
    this.undoStack = [];
    this.redoStack = [];
    this.saveTimer = null;
    this.dirty = false;
    this._changeVersion = 0;
    this._textHist = false;
    this._styleHist = false;
    this._saving = null;
    this._pendingSeek = 0;
    this._drag = null;
    this._sbDrag = null;
    this._subDrag = null;
    this._relayouting = false;
    this._relayoutProgress = 0;
    this._relayoutTarget = null;
    this._relayoutUI = null;
    this._hover = null;
    this._raf = null;
    this._observers = [];
    this._tickBound = () => this._tick();
    this._keydownBound = e => this._onKeydown(e);
    window.addEventListener('keydown', this._keydownBound);
    this.previewProgress = 0;
    this.previewError = '';
    this._exporting = false;
    this.snapEnabled = true;
    this.timelineTool = 'select'; // 'select' = 点击模式；'pan' = 拖拽平移模式
    this._dualHintShown = false;
  }

  /* ----------------------------- 基础状态 ----------------------------- */
  isOpen() { return !!(this.project && this.els && document.body.contains(this.els.root)); }
  get duration() {
    const p = this.project;
    if (!p) return 1;
    let d = Number(p.duration) || 0;
    for (const c of p.cues || []) d = Math.max(d, Number(c.end) || 0);
    return Math.max(0.2, d);
  }
  currentCue() { return this.project && this.selectedId ? this.project.cues.find(c => c.id === this.selectedId) || null : null; }
  _selectedCues() { return this.project ? this.project.cues.filter(c => this.selectedIds.has(c.id)) : []; }
  _isBatchSelection() { return this.editMode === 'single' && this.selectedIds.size > 1; }
  _applySelection(ids, primaryId = null) {
    const valid = new Set();
    for (const id of ids || []) if (this.project.cues.some(c => c.id === id)) valid.add(id);
    this.selectedIds = valid;
    if (primaryId && valid.has(primaryId)) this.selectedId = primaryId;
    else if (this.selectedId && valid.has(this.selectedId)) { /* 保留主字幕 */ }
    else { const first = this.project.cues.find(c => valid.has(c.id)); this.selectedId = first ? first.id : null; }
  }
  /** 轨道默认样式：下层(0)默认底部；上层(1)默认画面顶部(valign=top)，并有独立的 trackStyles 覆盖。
   *  上下两行样式彼此独立 → 统一修改某一行不会影响另一行。 */
  defaultStyle(track = 0) {
    const tr = Number(track) === 1 ? 1 : 0;
    const base = { ...FALLBACK_STYLE, ...(this.project && this.project.defaultStyle || {}) };
    if (tr === 1) base.valign = 'top';
    const ts = this.project && this.project.trackStyles;
    const ov = ts && typeof ts === 'object' ? (ts[tr] || ts[String(tr)] || null) : null;
    return { ...base, ...(ov && typeof ov === 'object' ? ov : {}) };
  }
  effectiveStyle(cue) { return { ...this.defaultStyle(cue && Number(cue.track) === 1 ? 1 : 0), ...(cue && cue.style || {}) }; }
  _globalTrack() { return Number(this.globalTrack) === 1 ? 1 : 0; }
  _targetTrack() {
    if (this.editMode === 'global') return this._globalTrack();
    const cur = this.editMode === 'single' ? this.currentCue() : null;
    return cur ? (Number(cur.track) === 1 ? 1 : 0) : 0;
  }
  /** 首次按行统一修改前，把两条轨道当前完整样式各自冻结下来，保证修改一行时另一行完全不受影响。 */
  _ensureTrackStyles() {
    if (!this.project.trackStyles || typeof this.project.trackStyles !== 'object') this.project.trackStyles = {};
    for (const tr of [0, 1]) {
      const key = String(tr);
      if (!this.project.trackStyles[key] || typeof this.project.trackStyles[key] !== 'object') {
        this.project.trackStyles[key] = { ...this.defaultStyle(tr) };
      }
    }
    return this.project.trackStyles;
  }
  limits() {
    const s = (this.project && this.project.presetSnapshot) || {};
    return { maxCps: Number(s.maxCps) || 9, minDuration: Number(s.minDuration) || 0.8, maxChars: Number(s.maxChars) || 16, maxLines: Number(s.maxLines) || 2 };
  }
  getTime() {
    const v = this.video;
    if (v && v.readyState >= 1 && v.src) return v.currentTime || 0;
    return this._pendingSeek || 0;
  }
  /* ----------------------------- 打开项目 ----------------------------- */
  async open(projectId) {
    if (!this.api) return false;
    const data = await this.api.project.load(projectId);
    if (!data || !Array.isArray(data.cues)) return false;
    this._teardown();
    const p = data;
    p.id = p.id || projectId;
    p.width = Number(p.width) || 1920; p.height = Number(p.height) || 1080;
    p.duration = Number(p.duration) || 0;
    p.defaultStyle = { ...FALLBACK_STYLE, ...(p.defaultStyle || {}) };
    p.trackStyles = (p.trackStyles && typeof p.trackStyles === 'object') ? { ...p.trackStyles } : {};
    p.leadSeconds = Math.min(5, Math.max(0, Number(p.leadSeconds) || 0));
    p.leadApplied = Number.isFinite(Number(p.leadApplied)) ? Math.min(5, Math.max(0, Number(p.leadApplied))) : p.leadSeconds;
    p.cues = [...p.cues].sort((a, b) => (a.start || 0) - (b.start || 0)).map((c, i) => ({
      id: String(c.id || `c${i + 1}`), start: Number(c.start) || 0, end: Number(c.end) || 0,
      ja: typeof c.ja === 'string' ? c.ja : '', text: typeof c.text === 'string' ? c.text : '',
      style: c.style && typeof c.style === 'object' ? { ...c.style } : {},
      locked: Array.isArray(c.locked) ? c.locked.filter(k => STYLE_LOCK_KEYS.includes(k)) : [],
      track: Number(c.track) === 1 ? 1 : 0,
      tone: typeof c.tone === 'string' ? c.tone : '',
      flags: Array.isArray(c.flags) ? [...c.flags] : [], cps: Number(c.cps) || 0,
    }));
    p.exports = Array.isArray(p.exports) ? p.exports : [];
    this.project = p;
    this.selectedId = null;
    this.selectedIds = new Set();
    this.editMode = null;
    this.globalTrack = 0; // 统一修改当前作用的轨道行：0=下层正常位置，1=上层画面上方
    this.undoStack = []; this.redoStack = [];
    this.dirty = false; this._changeVersion = 0; this._textHist = false; this._styleHist = false;
    this._pendingSeek = 0;
    this._hover = null; this._drag = null; this._subDrag = null;
    this.snapEnabled = true; this.timelineTool = 'select'; this._dualHintShown = false;
    this.previewProgress = 0; this.previewError = '';
    this.noVideo = !String(p.videoPath || '').trim();
    this._renderSkeleton();
    this._cacheRefs();
    this._bindEditorEvents();
    this._initView();
    this.renderInspector();
    this._updateUndoRedo();
    this._setSaveState('saved');
    this._setPlayIcon(false);
    this._initPreview();
    return true;
  }

  _teardown() {
    if (this.saveTimer) { clearTimeout(this.saveTimer); this.saveTimer = null; }
    if (this._raf) { cancelAnimationFrame(this._raf); this._raf = null; }
    this._stopScrubAutoScroll();
    for (const ob of this._observers) { try { ob.disconnect(); } catch { /* ignore */ } }
    this._observers = [];
    try { if (this.video) { this.video.pause(); this.video.removeAttribute('src'); this.video.load(); } } catch { /* ignore */ }
    this.video = null; this.ctx = null; this.els = null;
    this.selectedIds = new Set(); this._drag = null;
    if (this.project) { /* keep data for save? If switching projects unsaved saved via onHide before open */ }
  }

  /* 离开编辑器视图时：暂停并落盘 */
  onHide() {
    if (!this.isOpen()) return;
    try { this.video.pause(); } catch { /* ignore */ }
    this._stopScrubAutoScroll();
    if (this._raf) { cancelAnimationFrame(this._raf); this._raf = null; }
    if (this.dirty) this.saveNow();
  }
  onShow() {
    if (!this.isOpen()) return;
    this.layoutPreview();
    this.resizeCanvas();
    this._updateScrollbar();
    this.drawTimeline();
    this.updatePreviewOverlay();
    // 设置里新安装的字体回到编辑器后立即出现在下拉框中
    this.renderInspector(true);
  }
  close() {
    this._teardown();
    this.project = null; this.selectedId = null;
  }

  /* ----------------------------- DOM 骨架 ----------------------------- */
  _renderSkeleton() {
    const p = this.project;
    const lm = p.lineMode || (Number((p.presetSnapshot || {}).maxLines) === 1 ? 'single' : 'double');
    const view = document.querySelector('#view-editor');
    view.innerHTML = `<div class="editor-shell" id="edRoot">
      <div class="editor-top">
        <div class="editor-top-left">
          <button type="button" class="btn btn-ghost btn-sm ed-back" data-ed="back" title="返回工作台">${this.icon('workbench', 15)} 工作台</button>
          <div class="editor-title-wrap">
            <span class="editor-kicker">字幕编辑</span>
            <h1 class="editor-title" title="${escHtml(p.videoName || '')}">${escHtml(p.videoName || '未命名字幕项目')}</h1>
          </div>
          <span class="pill pill-editable ed-preset-pill" title="生成时使用的预设">${escHtml(p.presetName || '默认预设')}</span>
        </div>
        <div class="editor-top-right">
          <span class="ed-save-state" id="edSaveState">${this.icon('check', 12, 2.2)} 已保存</span>
          <span class="ed-top-sep"></span>
          <button type="button" class="icon-btn" data-ed="undo" title="撤销 Ctrl+Z" aria-label="撤销">${this.icon('undo', 16)}</button>
          <button type="button" class="icon-btn" data-ed="redo" title="重做 Ctrl+Y" aria-label="重做">${this.icon('redo', 16)}</button>
          <span class="ed-top-sep"></span>
          <button type="button" class="btn btn-ghost btn-sm ed-close-project" data-ed="close-project" title="保存并关闭当前字幕编辑工作，返回字幕编辑首页">${this.icon('x', 13)} 关闭项目</button>
          <button type="button" class="btn btn-soft btn-sm" data-ed="import-subtitle" title="直接导入 ASS / SSA / SRT 字幕文件进行编辑，可选择是否同时导入视频">${this.icon('fileText', 14)} 导入字幕</button>
          <button type="button" class="btn btn-soft btn-sm" data-ed="export-srt" title="导出纯文本 SRT">${this.icon('download', 14)} 导出 SRT</button>
          <button type="button" class="btn btn-primary btn-sm" data-ed="export-ass" title="导出保留字体、颜色、位置的 ASS">${this.icon('download', 14)} 导出 ASS</button>
        </div>
      </div>
      <div class="ed-export-bar" id="edExportBar" hidden></div>
      <div class="editor-body">
        <div class="editor-main">
          <div class="preview-card card">
            <div class="preview-stage" id="edStage">
              <video id="edVideo" preload="auto" playsinline></video>
              <div class="ed-no-video-note" id="edNoVideoNote" hidden>${this.icon('subtitles', 16, 1.6)}<span>仅字幕编辑 · 未导入视频，不播放视频</span></div>
              <div class="preview-sub-layer" id="edSubLayer"><div class="preview-sub" id="edSub"></div><div class="preview-sub" id="edSub2"></div></div>
              <div class="preview-loading" id="edPreviewLoading">
                <div class="preview-loading-ic">${this.icon('film', 26, 1.5)}</div>
                <div class="preview-loading-title" id="edPreviewLoadingTitle">正在准备预览视频…</div>
                <div class="preview-loading-bar"><i id="edPreviewBar" style="width:4%"></i></div>
                <div class="preview-loading-sub" id="edPreviewLoadingSub">首次打开会自动生成一个轻量预览代理，不改动原视频</div>
              </div>
            </div>
            <div class="preview-controls">
              <button type="button" class="ed-play" id="edPlay" data-ed="play" title="播放 / 暂停（空格）" aria-label="播放或暂停">${this.icon('play', 15)}</button>
              <span class="ed-time"><b id="edCurTime">00:00.000</b> <i>/</i> <span id="edDur">--:--</span></span>
              <span class="ed-quality" id="edQualityHint">共 ${p.cues.length} 条字幕</span>
              <span class="ed-controls-spacer"></span>
              <span class="ed-hint">${this.icon('mousePointer', 12)} 拖动预览字幕改位置 · 空格播放 · Ctrl+滚轮缩放轨道 · 拖气泡改时间/上下拖到上层轨道</span>
            </div>
          </div>
          <div class="timeline-card card">
            <div class="tl-toolbar">
              <div class="tl-tools-left">
                <button type="button" class="btn btn-soft btn-sm" data-ed="add-cue" title="在播放头处添加一条字幕">${this.icon('plus', 13)} 添加字幕</button>
                <button type="button" class="btn btn-ghost btn-sm" data-ed="fit" title="缩放以显示完整时间轴">${this.icon('fit', 13)} 适应全片</button>
                <span class="tl-sep"></span>
                <div class="tl-tool-switch" role="group" aria-label="时间轴鼠标工具（点击 / 拖拽）" title="像剪映一样自由切换：点击模式用鼠标点选/定位/拖字幕；拖拽模式用鼠标拖动平移时间轴">
                  <button type="button" class="tl-tool-btn is-active" data-ed="timeline-tool" data-tool="select" aria-pressed="true">${this.icon('mousePointer', 12)} 点击</button>
                  <button type="button" class="tl-tool-btn" data-ed="timeline-tool" data-tool="pan" aria-pressed="false">${this.icon('move', 12)} 拖拽</button>
                </div>
                <span class="tl-sep"></span>
                <button type="button" class="icon-btn" data-ed="zoom-out" title="缩小时间轴">${this.icon('zoomOut', 15)}</button>
                <input type="range" class="range tl-zoom" id="edZoom" min="0" max="1000" step="1" aria-label="时间轴缩放">
                <button type="button" class="icon-btn" data-ed="zoom-in" title="放大时间轴">${this.icon('zoomIn', 15)}</button>
              </div>
              <div class="tl-tools-right">
                <div class="ed-line-toggle" role="group" aria-label="字幕行数（重新排版当前项目）" title="单/双行切换：重新排版当前项目的字幕文字与时间，不需要重新识别或翻译">
                  <span class="ed-line-label">字幕行数</span>
                  <button type="button" class="${lm === 'single' ? 'is-active' : ''}" data-ed="relayout" data-mode="single" aria-pressed="${lm === 'single'}">单行</button>
                  <button type="button" class="${lm === 'double' ? 'is-active' : ''}" data-ed="relayout" data-mode="double" aria-pressed="${lm === 'double'}">双行</button>
                </div>
                <label class="tl-check tl-lead" title="字幕整体提前量（秒）：所有字幕的入点与出点同时提前 N 秒，显示时长不变；默认 0 = 不提前。范围 0–5 秒。"><span>字幕提前</span><input type="number" class="ed-lead-input" id="edLead" min="0" max="5" step="0.05" value="${Math.round((Number(p.leadSeconds) || 0) * 100) / 100}" aria-label="字幕整体提前秒数"><span>秒</span></label>
                <label class="tl-check" title="吸附：拖动字幕时自动贴齐固定光标（播放头）与其他字幕边缘；关闭后自由放置"><input type="checkbox" id="edSnap" checked><span>吸附</span></label>
                <label class="tl-check" title="播放时自动滚动时间轴"><input type="checkbox" id="edFollow" checked><span>跟随播放头</span></label>
              </div>
            </div>
            <div class="tl-canvas-wrap" id="edTlWrap">
              <canvas id="edTimeline"></canvas>
              <div class="tl-tooltip" id="edTlTip" hidden></div>
              <div class="tl-empty" id="edTlEmpty" hidden>还没有字幕，点击「添加字幕」开始</div>
            </div>
            <div class="tl-scrollbar" id="edScrollbar"><div class="tl-thumb" id="edScrollThumb"></div></div>
          </div>
        </div>
        <aside class="editor-inspector card" id="edInspector"></aside>
      </div>
    </div>`;
  }

  _cacheRefs() {
    const $ = s => document.querySelector(s);
    const root = $('#edRoot');
    this.els = {
      root, stage: $('#edStage'), subLayer: $('#edSubLayer'), sub: $('#edSub'),
      subs: [$('#edSub'), $('#edSub2')].filter(Boolean),
      loading: $('#edPreviewLoading'), loadingTitle: $('#edPreviewLoadingTitle'), loadingSub: $('#edPreviewLoadingSub'), loadingBar: $('#edPreviewBar'),
      playBtn: $('#edPlay'), curTime: $('#edCurTime'), dur: $('#edDur'), quality: $('#edQualityHint'),
      tlWrap: $('#edTlWrap'), canvas: $('#edTimeline'), tip: $('#edTlTip'), tlEmpty: $('#edTlEmpty'),
      scrollbar: $('#edScrollbar'), scrollThumb: $('#edScrollThumb'), zoom: $('#edZoom'), follow: $('#edFollow'), snap: $('#edSnap'), lead: $('#edLead'),
      inspector: $('#edInspector'), saveState: $('#edSaveState'), exportBar: $('#edExportBar'), noVideoNote: $('#edNoVideoNote'),
      undo: root.querySelector('[data-ed="undo"]'), redo: root.querySelector('[data-ed="redo"]'),
    };
    this.video = $('#edVideo');
  }

  _initView() {
    this.view.start = 0;
    const D = this.duration;
    const wrapW = Math.max(320, this.els.tlWrap.clientWidth || 900);
    const visible = Math.min(D, 60);
    this.view.pps = clamp(wrapW / Math.max(1, visible), 0.05, MAX_PPS);
    // 让第一句字幕通常出现在视野内
    if (this.project.cues.length && this.project.cues[0].start > visible * 0.85) {
      this.view.start = Math.max(0, this.project.cues[0].start - visible * 0.15);
    }
    this._refreshZoomSlider();
  }

  /* ----------------------------- 事件绑定 ----------------------------- */
  _bindEditorEvents() {
    const root = this.els.root, video = this.video;
    root.addEventListener('click', e => {
      const el = e.target.closest('[data-ed]');
      if (!el) return;
      this._onToolbarAction(el.dataset.ed, el);
    });
    // 预览字幕：最多两条同时显示（时间重叠的双轨字幕），均可直接拖拽改位置
    for (const subEl of this.els.subs) {
      subEl.addEventListener('pointerdown', e => this._onSubDown(e));
      subEl.addEventListener('pointermove', e => this._onSubMove(e));
      subEl.addEventListener('pointerup', e => this._onSubUp(e));
      subEl.addEventListener('pointercancel', e => this._onSubUp(e));
      subEl.addEventListener('click', e => e.stopPropagation());
    }
    this.els.canvas.addEventListener('pointerdown', e => this._onCanvasDown(e));
    this.els.canvas.addEventListener('pointermove', e => this._onCanvasMove(e));
    this.els.canvas.addEventListener('pointerup', e => this._onCanvasUp(e));
    this.els.canvas.addEventListener('pointercancel', e => this._onCanvasUp(e));
    this.els.canvas.addEventListener('pointerleave', () => { if (!this._drag) { this._hover = null; this.els.canvas.style.cursor = 'default'; this.drawTimeline(); } });
    this.els.canvas.addEventListener('wheel', e => this._onWheel(e), { passive: false });
    this.els.canvas.addEventListener('contextmenu', e => e.preventDefault());
    this.els.scrollbar.addEventListener('pointerdown', e => this._onScrollbarDown(e));
    this.els.scrollbar.addEventListener('pointermove', e => this._onScrollbarMove(e));
    this.els.scrollbar.addEventListener('pointerup', e => { this._sbDrag = null; });
    this.els.scrollbar.addEventListener('pointercancel', () => { this._sbDrag = null; });
    this.els.zoom.addEventListener('input', () => {
      const v = Number(this.els.zoom.value) / 1000;
      const pps = MIN_PPS * Math.pow(MAX_PPS / MIN_PPS, v);
      this._setZoom(pps, this.cw / 2);
    });
    if (this.els.lead) {
      this.els.lead.addEventListener('change', () => { this.setSubtitleLead(this.els.lead.value); });
      this.els.lead.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); this.els.lead.blur(); this.setSubtitleLead(this.els.lead.value); } });
    }
    if (this.els.snap) {
      this.els.snap.checked = this.snapEnabled;
      this.els.snap.addEventListener('change', () => {
        this.snapEnabled = !!this.els.snap.checked;
        if (this._drag && this._drag.snapAt != null) { this._drag.snapAt = null; }
        this.drawTimeline();
      });
    }
    this.els.stage.addEventListener('click', e => {
      if (e.target.closest('#edPreviewLoading') || e.target.closest('#edSub')) return;
      this.togglePlay();
    });
    video.addEventListener('loadedmetadata', () => {
      this.layoutPreview();
      this.els.dur.textContent = fmtClock(this.duration, true);
      if (this._pendingSeek > 0) { try { video.currentTime = this._pendingSeek; } catch { /* ignore */ } }
      this.updatePreviewOverlay(); this.updateTimeUI(); this.drawTimeline();
    });
    video.addEventListener('timeupdate', () => { if (video.paused) { this.updateTimeUI(); this.updatePreviewOverlay(); this.drawTimeline(); } });
    video.addEventListener('seeked', () => { this.updateTimeUI(); this.updatePreviewOverlay(); this.drawTimeline(); });
    video.addEventListener('play', () => { this._setPlayIcon(true); this._startTick(); });
    video.addEventListener('pause', () => { this._setPlayIcon(false); this.updateTimeUI(); this.updatePreviewOverlay(); this.drawTimeline(); });
    video.addEventListener('ended', () => { this._setPlayIcon(false); });
    video.addEventListener('error', () => {
      if (this.previewError) return;
      this._showPreviewError('预览播放失败：浏览器无法解码该预览文件');
    });

    // 右侧属性面板（事件委托）
    const insp = this.els.inspector;
    insp.addEventListener('click', e => {
      const modeBtn = e.target.closest('[data-ed-mode]'); if (modeBtn) { this.setEditMode(modeBtn.dataset.edMode); return; }
      const lockBtn = e.target.closest('[data-ed-lock]'); if (lockBtn) { this.toggleFieldLock(lockBtn.dataset.edLock); return; }
      const nav = e.target.closest('[data-ed-nav]'); if (nav) { this.navigateCue(Number(nav.dataset.edNav)); return; }
      const tog = e.target.closest('[data-ed-toggle]'); if (tog) { this.toggleStyleBool(tog.dataset.edToggle, tog); this._styleHist = false; return; }
      const seg = e.target.closest('[data-ed-seg]'); if (seg) { this.setStyleField(seg.dataset.edSeg, seg.dataset.value, seg); this._styleHist = false; return; }
      const act = e.target.closest('[data-ed-action]'); if (act) { this.onInspectorAction(act.dataset.edAction, act); return; }
      const openF = e.target.closest('[data-ed-open-folder]');
      if (openF && this.api) this.openRevealPath(openF.dataset.edOpenFolder);
    });
    insp.addEventListener('input', e => {
      const t = e.target;
      if (t.id === 'edText') { this.onTextInput(t); return; }
      if (t.dataset && t.dataset.edStyle) { this.onStyleControl(t); return; }
    });
    insp.addEventListener('change', e => {
      const t = e.target;
      if (t.id === 'edStart' || t.id === 'edEnd') this.onTimeInput(t.id === 'edStart' ? 'start' : 'end', t.value, t);
      else if (t.dataset && t.dataset.edStyle) { this.onStyleControl(t); this._styleHist = false; }
    });
    insp.addEventListener('focusout', e => {
      if (e.target.id === 'edText') { this._textHist = false; }
      if (e.target.id === 'edStart' || e.target.id === 'edEnd') this.syncInspectorMeta();
      if (e.target.dataset && e.target.dataset.edStyle) this._styleHist = false;
    });

    video.addEventListener('loadeddata', () => { this.updatePreviewOverlay(); });
    this.els.exportBar.addEventListener('click', e => {
      const b = e.target.closest('[data-ed-bar-action]');
      if (!b) return;
      if (b.dataset.edBarAction === 'folder') this.openRevealPath(b.dataset.path);
      else if (b.dataset.edBarAction === 'close') this.els.exportBar.hidden = true;
    });

    // 尺寸变化
    if (window.ResizeObserver) {
      const ro = new ResizeObserver(() => {
        if (!this.isOpen() || document.querySelector('#view-editor').hidden) return;
        this.layoutPreview(); this.resizeCanvas(); this._updateScrollbar(); this.drawTimeline();
      });
      ro.observe(this.els.stage); ro.observe(this.els.tlWrap);
      this._observers.push(ro);
    }
    window.addEventListener('resize', this._onWinResize = () => {
      if (!this.isOpen() || document.querySelector('#view-editor').hidden) return;
      this.layoutPreview(); this.resizeCanvas(); this._updateScrollbar(); this.drawTimeline();
    });
  }

  /* ----------------------------- 预览视频 ----------------------------- */
  async _initPreview() {
    const p = this.project;
    if (!p || !this.video) return;
    if (this.noVideo) {
      this.previewError = ''; this.previewProgress = 100;
      if (this.els.loading) this.els.loading.hidden = true;
      if (this.els.stage) this.els.stage.classList.add('is-subtitle-only');
      if (this.els.noVideoNote) this.els.noVideoNote.hidden = false;
      if (this.els.playBtn) { this.els.playBtn.disabled = true; this.els.playBtn.title = '仅编辑字幕模式不播放视频'; }
      try { this.video.style.display = 'none'; } catch { /* ignore */ }
      this.layoutPreview(); this.updateTimeUI(); this.updatePreviewOverlay(); this.drawTimeline();
      return;
    }
    this.els.loading.hidden = false;
    this.els.loading.classList.remove('is-error');
    this.els.loadingBar.style.width = '4%';
    this.els.loadingTitle.textContent = '正在准备预览视频…';
    this.els.loadingSub.textContent = '首次打开会自动生成一个轻量预览代理，不改动原视频';
    this.previewProgress = 0; this.previewError = '';
    try {
      const res = await this.api.preview.ensure({ projectId: p.id, videoPath: p.videoPath });
      if (!this.project || this.project.id !== p.id || !this.video) return;
      this.els.loading.hidden = true;
      this.video.src = `${res.url}${res.url.includes('?') ? '&' : '?'}v=${Date.now()}`;
      this.video.load();
      this.layoutPreview();
    } catch (err) {
      if (!this.project || this.project.id !== p.id) return;
      this._showPreviewError('预览准备失败：' + String(err && err.message || err));
    }
  }
  async openRevealPath(targetPath) {
    if (!this.api || typeof this.api.showItemInFolder !== 'function') return;
    let res = null; let err = '';
    try { res = await this.api.showItemInFolder(targetPath); } catch (e) { err = String(e && e.message || e); }
    if (res && res.ok) return;
    if (typeof this.api.openOutputDir === 'function') {
      try { const fallbackErr = await this.api.openOutputDir(); if (!fallbackErr) return; err = fallbackErr || err; } catch (e) { err = err || String(e && e.message || e); }
    }
    const msg = (res && res.error) || err || '文件或所在文件夹不存在';
    if (typeof this.toast === 'function') this.toast('无法打开文件夹：' + msg, 'info');
  }

  _showPreviewError(msg) {
    this.previewError = msg;
    if (!this.els || !this.els.loading) return;
    this.els.loading.hidden = false;
    this.els.loading.classList.add('is-error');
    this.els.loadingTitle.textContent = '预览暂不可用';
    this.els.loadingSub.textContent = msg;
    this.els.loadingBar.style.width = '100%';
  }
  handlePreviewProgress(ev) {
    if (!ev || ev.projectId !== this.project?.id) return;
    if (this.els && this.els.loading && !this.els.loading.hidden) {
      const pct = clamp(Number(ev.progress) || 0, 0, 100);
      this.els.loadingBar.style.width = `${Math.max(4, pct)}%`;
      this.els.loadingTitle.textContent = `正在准备预览视频… ${Math.round(pct)}%`;
      this.els.loadingSub.textContent = '首次打开会自动生成一个轻量预览代理，不改动原视频';
    }
  }
  layoutPreview() {
    if (!this.els || !this.els.stage || !this.els.subLayer) return;
    const W = this.els.stage.clientWidth, H = this.els.stage.clientHeight;
    if (!W || !H) return;
    const p = this.project || {};
    const vw = (this.video && this.video.videoWidth) || p.width || 16;
    const vh = (this.video && this.video.videoHeight) || p.height || 9;
    const scale = Math.min(W / vw, H / vh);
    const dw = vw * scale, dh = vh * scale;
    this.previewRect = { left: (W - dw) / 2, top: (H - dh) / 2, width: dw, height: dh };
    this.els.subLayer.style.left = `${this.previewRect.left}px`;
    this.els.subLayer.style.top = `${this.previewRect.top}px`;
    this.els.subLayer.style.width = `${dw}px`;
    this.els.subLayer.style.height = `${dh}px`;
  }
  _anchorFracs(st) {
    const align = st && st.align === 'left' ? 'left' : st && st.align === 'right' ? 'right' : 'center';
    return { ax: align === 'left' ? 0 : align === 'right' ? 1 : 0.5, ay: st && st.valign === 'top' ? 0 : 1 };
  }
  /** 样式当前实际锚点位置（0~1）：自定义 posX/posY 优先，否则按对齐方式与 5.5% 边距计算。 */
  effectivePosition(st) {
    const s = st || {};
    if (s.posX != null && s.posY != null && s.posX !== '' && s.posY !== '') {
      const x = Number(s.posX), y = Number(s.posY);
      if (Number.isFinite(x) && Number.isFinite(y)) return { x: clamp(x, 0, 1), y: clamp(y, 0, 1) };
    }
    const { ax, ay } = this._anchorFracs(s);
    return { x: ax === 0 ? 0.055 : ax === 1 ? 0.945 : 0.5, y: ay === 0 ? 0.055 : 0.945 };
  }
  _fontStack(family) {
    try { return this.fontCss ? this.fontCss(family) : fallbackFontCss(family); }
    catch { return fallbackFontCss(family); }
  }
  updatePreviewOverlay() {
    if (!this.isOpen()) return;
    const t = this.getTime();
    // 支持最多两条时间重叠的字幕同时在预览中显示（双轨）；按轨道 0→1 分配叠加元素
    const active = this.project.cues
      .filter(c => c.start <= t + 0.0005 && t < c.end - 0.0005 && c.text)
      .sort((a, b) => (this._cueTrack(a) - this._cueTrack(b)) || (a.start - b.start))
      .slice(0, 2);
    const subEls = this.els.subs || [this.els.sub];
    for (let i = 0; i < subEls.length; i++) {
      const el = subEls[i]; const cue = active[i];
      if (!cue) { el.style.display = 'none'; delete el.dataset.cueId; continue; }
      // 淡入 / 淡出预览：分别按各自时长与当前播放时间计算透明度倍率，与 ASS \fad 效果一致
      const st = this.effectiveStyle(cue);
      const dur = Math.max(0.001, cue.end - cue.start);
      let fadeMul = 1;
      if (st.fadeIn) {
        const fi = Math.max(0, Math.min(dur, Number(st.fadeInDuration) || 0));
        if (fi > 0) fadeMul = Math.min(fadeMul, clamp((t - cue.start) / fi, 0, 1));
      }
      if (st.fadeOut) {
        const fo = Math.max(0, Math.min(dur, Number(st.fadeOutDuration) || 0));
        if (fo > 0) fadeMul = Math.min(fadeMul, clamp((cue.end - t) / fo, 0, 1));
      }
      this._renderOverlayElement(el, cue, fadeMul);
    }
  }
  _renderOverlayElement(sub, cue, fadeMul = 1) {
    const st = this.effectiveStyle(cue);
    const rect = this.previewRect || { height: this.els.stage.clientHeight || 400, width: this.els.stage.clientWidth || 800 };
    const scale = Math.max(0.15, (rect.height || 360) / 1080);
    let pos = this.effectivePosition(st);
    const { ax, ay } = this._anchorFracs(st);
    // 上层轨道且未单独固定位置时，默认显示在下层字幕上方（约 80% 高度）；固定过位置则按自定义位置显示
    // 上层轨道默认样式为顶部对齐（valign=top），按 effectivePosition 显示在画面上方；
    // 用户为该行统一设置底部对齐或自由位置时，按该行自己的样式显示（不再强制 80%）。
    sub.dataset.cueId = cue.id;
    sub.style.display = 'block';
    sub.textContent = cue.text;
    sub.style.fontFamily = this._fontStack(st.font);
    sub.style.fontSize = `${(Number(st.fontSize) || 44) * scale}px`;
    sub.style.color = st.textColor || '#FFFFFF';
    sub.style.fontWeight = st.bold ? '750' : '500';
    sub.style.fontStyle = st.italic ? 'italic' : 'normal';
    sub.style.textDecoration = st.underline ? 'underline' : 'none';
    sub.style.opacity = String(clamp((Number(st.opacity) ?? 1) * fadeMul, 0, 1));
    sub.style.webkitTextStroke = `${Math.max(0, (Number(st.outlineWidth) || 0) * scale)}px ${st.outlineColor || '#1E2A26'}`;
    const align = st.align || 'center';
    // 统一用「锚点 + 百分比平移」定位：与 ASS \an / \pos 的锚点语义一致
    sub.style.left = `${(pos.x * 100).toFixed(3)}%`;
    sub.style.top = `${(pos.y * 100).toFixed(3)}%`;
    sub.style.right = 'auto';
    sub.style.bottom = 'auto';
    sub.style.transform = `translate(${(-ax * 100).toFixed(1)}%, ${(-ay * 100).toFixed(1)}%)`;
    sub.style.textAlign = align;
  }

  /* ----------------------------- 预览字幕拖拽 ----------------------------- */
  _onSubDown(e) {
    if (e.button !== 0 || !this.isOpen() || !this.video || this.previewError) return;
    const subEl = e.currentTarget || this.els.sub;
    const cid = subEl.dataset.cueId;
    const cue = (cid && this.project.cues.find(c => c.id === cid)) || (() => {
      const t = this.getTime();
      return this.project.cues.find(c => c.start <= t + 0.0005 && t < c.end - 0.0005);
    })();
    if (!cue || !cue.text) return;
    e.preventDefault(); e.stopPropagation();
    try { this.video.pause(); } catch { /* ignore */ }
    if (this.selectedId !== cue.id || this.editMode !== 'single' || this.selectedIds.size !== 1) this.selectCue(cue.id, { seek: false });
    const layer = this.els.subLayer.getBoundingClientRect();
    const box = subEl.getBoundingClientRect();
    if (!layer.width || !layer.height || !box.width) return;
    const st = this.effectiveStyle(cue);
    const pos = this.effectivePosition(st);
    const { ax, ay } = this._anchorFracs(st);
    const anchorX = box.left + ax * box.width;
    const anchorY = box.top + ay * box.height;
    this.pushHistory();
    const isGlobal = this.editMode === 'global';
    const tr = this._cueTrack(cue);
    if (isGlobal) this.globalTrack = tr;
    this._subDrag = {
      pointerId: e.pointerId, cueId: cue.id, subEl,
      layer: { left: layer.left, top: layer.top, width: layer.width, height: layer.height },
      dx: e.clientX - anchorX, dy: e.clientY - anchorY,
      startPos: { x: pos.x, y: pos.y },
      global: isGlobal,
      globalSnap: isGlobal ? this._prepareGlobalPositionSnapshot(tr) : null,
    };
    try { subEl.setPointerCapture(e.pointerId); } catch { /* ignore */ }
    subEl.classList.add('is-dragging');
    this._styleHist = false;
  }
  _onSubMove(e) {
    const d = this._subDrag;
    if (!d || d.pointerId !== e.pointerId) return;
    const cue = this.project.cues.find(c => c.id === d.cueId);
    if (!cue) return;
    e.preventDefault(); e.stopPropagation();
    const nx = clamp((e.clientX - d.dx - d.layer.left) / d.layer.width, 0, 1);
    const ny = clamp((e.clientY - d.dy - d.layer.top) / d.layer.height, 0, 1);
    if (d.global && d.globalSnap) {
      // 统一修改拖动预览字幕：整行等量相对平移，保留各字幕相对位置；锁定位置的字幕不移动。
      this._applyGlobalPositionMove(d.globalSnap, nx - d.startPos.x, ny - d.startPos.y);
    } else {
      cue.style = cue.style || {};
      cue.style.posX = Math.round(nx * 10000) / 10000;
      cue.style.posY = Math.round(ny * 10000) / 10000;
    }
    this.markDirty();
    this.updatePreviewOverlay();
    this.syncPositionUI();
    this.drawTimeline();
  }
  _onSubUp(e) {
    const d = this._subDrag;
    if (!d || d.pointerId !== e.pointerId) return;
    this._subDrag = null;
    const el = d.subEl || this.els.sub;
    try { el.releasePointerCapture(e.pointerId); } catch { /* ignore */ }
    el.classList.remove('is-dragging');
    this.syncPositionUI();
  }
  togglePlay() {
    const v = this.video;
    if (!v || !v.src || this.previewError) return;
    if (v.paused) { v.play().catch(() => {}); } else v.pause();
  }
  _setPlayIcon(playing) {
    if (this.els && this.els.playBtn) this.els.playBtn.innerHTML = this.icon(playing ? 'pause' : 'play', 15);
  }
  _startTick() {
    if (this._raf) return;
    this._raf = requestAnimationFrame(this._tickBound);
  }
  _tick() {
    this._raf = null;
    if (!this.isOpen()) return;
    const v = this.video;
    if (!v || v.paused) return;
    const t = v.currentTime || 0;
    const D = this.duration;
    const visible = this.cw / this.view.pps;
    if (this.els.follow.checked && (t > this.view.start + visible * 0.93 || t < this.view.start + visible * 0.02)) {
      this.view.start = clamp(t - visible * 0.12, 0, Math.max(0, D - visible));
      this._updateScrollbar();
    }
    this.updateTimeUI();
    this.updatePreviewOverlay();
    this.drawTimeline();
    this._raf = requestAnimationFrame(this._tickBound);
  }
  seekTo(sec) {
    const D = this.duration;
    const target = clamp(Number(sec) || 0, 0, Math.max(0, D - 0.001));
    this._pendingSeek = target;
    const v = this.video;
    if (v && v.readyState >= 1 && v.src) { try { v.currentTime = target; } catch { /* ignore */ } }
    this.updateTimeUI();
    this.updatePreviewOverlay();
    this.drawTimeline();
  }
  _prevSeekTime() { return this._pendingSeek != null ? this._pendingSeek : 0; }
  updateTimeUI() {
    if (!this.els) return;
    const t = this.getTime();
    this.els.curTime.textContent = fmtClock(t, true);
    this.els.dur.textContent = fmtClock(this.duration, true);
  }

  /* ----------------------------- 时间轴绘制 ----------------------------- */
  _cueTrack(cue) { return cue && Number(cue.track) === 1 ? 1 : 0; }
  /** 是否显示双轨：有任意字幕在上层轨道，或正在把字幕拖向上层。只有不使用双轨时才显示单轨。 */
  _isDualTrack() {
    if (!this.project) return false;
    if (this._drag && this._drag.mode === 'move') return !!(this._drag.dualAtStart || this._drag.trackTarget === 1);
    return this.project.cues.some(c => this._cueTrack(c) === 1);
  }
  _layoutMetrics() {
    const h = this.ch || 156;
    const rulerH = 26;
    const laneTop = 34;
    const laneH = Math.max(70, h - laneTop - 8);
    if (this._isDualTrack()) {
      const gap = 6;
      const rowH = (laneH - gap) / 2;
      const bubbleH = Math.min(30, Math.max(20, rowH - 12));
      const inset = (rowH - bubbleH) / 2;
      const trackY = { 1: laneTop + inset, 0: laneTop + rowH + gap + inset };
      const rows = [
        { y: laneTop, h: rowH, track: 1, label: '上层' },
        { y: laneTop + rowH + gap, h: rowH, track: 0, label: '下层' },
      ];
      return { rulerH, laneTop, laneH, bubbleH, bubbleY: trackY[0], trackY, rows, dual: true };
    }
    const bubbleH = 40;
    const bubbleY = laneTop + (laneH - bubbleH) / 2;
    const rows = [{ y: laneTop, h: laneH, track: 0, label: '' }];
    return { rulerH, laneTop, laneH, bubbleH, bubbleY, trackY: { 0: bubbleY, 1: bubbleY }, rows, dual: false };
  }
  resizeCanvas() {
    if (!this.els || !this.els.tlWrap || !this.els.canvas) return;
    const wrap = this.els.tlWrap;
    const w = Math.max(100, wrap.clientWidth), h = Math.max(100, wrap.clientHeight);
    const dpr = Math.max(1, Math.min(2.5, window.devicePixelRatio || 1));
    this.cw = w; this.ch = h; this.dpr = dpr;
    const c = this.els.canvas;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
      c.width = Math.round(w * dpr); c.height = Math.round(h * dpr);
    }
    this.ctx = c.getContext('2d');
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    // 夹紧视图
    this._clampView();
  }
  _clampView() {
    const D = this.duration, vis = this.cw / this.view.pps;
    if (vis >= D) this.view.start = 0;
    else this.view.start = clamp(this.view.start, 0, D - vis);
    this.view.pps = clamp(this.view.pps, MIN_PPS, MAX_PPS);
  }
  _refreshZoomSlider() {
    if (!this.els || !this.els.zoom) return;
    const v = Math.log(this.view.pps / MIN_PPS) / Math.log(MAX_PPS / MIN_PPS);
    this.els.zoom.value = String(Math.round(clamp(v, 0, 1) * 1000));
  }
  _setZoom(newPps, anchorX) {
    const old = this.view.pps;
    const pps = clamp(newPps, MIN_PPS, MAX_PPS);
    if (Math.abs(pps - old) < 1e-9) return;
    const D = this.duration;
    const ax = clamp(anchorX == null ? this.cw / 2 : anchorX, 0, this.cw);
    const anchorTime = this.view.start + ax / old;
    this.view.pps = pps;
    this.view.start = anchorTime - ax / pps;
    this._clampView();
    this._refreshZoomSlider();
    this._updateScrollbar();
    this.drawTimeline();
  }
  zoomBy(factor, anchorX) { this._setZoom(this.view.pps * factor, anchorX == null ? this.cw / 2 : anchorX); }
  fitAll() {
    const D = this.duration;
    const pps = clamp((this.cw - 24) / Math.max(0.2, D), MIN_PPS, MAX_PPS);
    this.view.pps = pps; this.view.start = 0;
    this._refreshZoomSlider(); this._updateScrollbar(); this.drawTimeline();
  }
  _updateScrollbar() {
    const sb = this.els && this.els.scrollbar, th = this.els && this.els.scrollThumb;
    if (!sb || !th) return;
    const D = this.duration, vis = this.cw / this.view.pps;
    const trackW = sb.clientWidth;
    if (trackW <= 0) return;
    if (vis >= D - 0.01) {
      th.style.width = `${trackW}px`; th.style.transform = 'translateX(0px)'; th.style.opacity = '.45'; sb.style.pointerEvents = 'none';
    } else {
      sb.style.pointerEvents = 'auto';
      const tw = Math.max(28, trackW * (vis / D));
      const maxStart = Math.max(0.0001, D - vis);
      const tx = (trackW - tw) * clamp(this.view.start / maxStart, 0, 1);
      th.style.width = `${tw}px`; th.style.transform = `translateX(${tx}px)`; th.style.opacity = '1';
    }
  }
  _tickSpec() {
    const pps = this.view.pps;
    const candidates = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400];
    let major = candidates[candidates.length - 1];
    for (const c of candidates) { if (c * pps >= 72) { major = c; break; } }
    let minor = major / 5;
    if (major < 1) minor = major / 5;
    return { major, minor };
  }
  _tickLabel(t, major) {
    const s = Math.max(0, t);
    if (major >= 60) {
      const total = Math.round(s);
      const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), ss = total % 60;
      return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${String(ss).padStart(2, '0')}` : `${m}:${String(ss).padStart(2, '0')}`;
    }
    if (major >= 1) {
      const total = Math.round(s);
      const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), ss = total % 60;
      return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${String(ss).padStart(2, '0')}` : `${m}:${String(ss).padStart(2, '0')}`;
    }
    const m = Math.floor(s / 60), ss = s - m * 60;
    return `${m}:${ss.toFixed(1).padStart(4, '0')}`;
  }
  _roundRect(ctx, x, y, w, h, r) {
    const rr = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.arcTo(x + w, y, x + w, y + h, rr);
    ctx.arcTo(x + w, y + h, x, y + h, rr);
    ctx.arcTo(x, y + h, x, y, rr);
    ctx.arcTo(x, y, x + w, y, rr);
    ctx.closePath();
  }
  _cueRect(cue) {
    const x0 = (cue.start - this.view.start) * this.view.pps;
    const x1 = (cue.end - this.view.start) * this.view.pps;
    const m = this._layoutMetrics();
    const track = this._cueTrack(cue);
    return { x0, x1, w: Math.max(3, x1 - x0), y: m.trackY[track] ?? m.bubbleY, h: m.bubbleH, track };
  }
  _timelinePalette() {
    const dark = document.documentElement.dataset.theme === 'dark';
    if (dark) return {
      tickMinor: 'rgba(200,230,215,.13)', tickMajor: 'rgba(200,230,215,.32)', tickLabel: '#a9c1b5', grid: 'rgba(200,230,215,.05)',
      laneUpper: 'rgba(255,255,255,.055)', laneFill: 'rgba(255,255,255,.075)', laneStroke: 'rgba(200,230,215,.12)', laneLabel: 'rgba(205,232,218,.45)', guide: 'rgba(200,240,220,.08)',
      selShadow: 'rgba(0,0,0,.55)', sel1: '#5e9e83', sel2: '#3d7661', hoverShadow: 'rgba(0,0,0,.35)', bubbleHover: 'rgba(51,76,64,.98)', bubbleIdle: 'rgba(28,46,38,.94)',
      selStroke: 'rgba(232,247,239,.38)', warnStroke: 'rgba(231,151,108,.82)', idleStroke: 'rgba(140,192,166,.45)',
      warnDot: '#f0a176', selText: '#f7fbf8', idleText: '#d9ece2', selBar: 'rgba(255,255,255,.85)', idleBar: 'rgba(160,212,186,.72)', handle: 'rgba(255,255,255,.75)',
      issueFill: 'rgba(105,55,51,.82)', issueHover: 'rgba(119,64,59,.9)', issueSel1: '#855a53', issueSel2: '#65433d', issueStroke: 'rgba(208,145,132,.55)', issueDot: '#cf9a8e', issueText: '#f0ddd8',
      snapPlayhead: 'rgba(240,150,125,.88)', snapCue: 'rgba(130,207,171,.88)', playhead: '#ff9d84',
      marqueeFill: 'rgba(104,167,139,.16)', marqueeStroke: 'rgba(150,215,185,.88)',
    };
    return {
      tickMinor: 'rgba(44,72,60,.11)', tickMajor: 'rgba(44,72,60,.28)', tickLabel: '#7c8d84', grid: 'rgba(44,72,60,.035)',
      laneUpper: 'rgba(255,255,255,.36)', laneFill: 'rgba(255,255,255,.42)', laneStroke: 'rgba(44,72,60,.08)', laneLabel: 'rgba(70,100,86,.42)', guide: 'rgba(72,106,90,.07)',
      selShadow: 'rgba(35,70,55,.35)', sel1: '#638f7a', sel2: '#43705c', hoverShadow: 'rgba(35,65,52,.10)', bubbleHover: 'rgba(255,255,255,.98)', bubbleIdle: 'rgba(255,255,255,.86)',
      selStroke: 'rgba(255,255,255,.38)', warnStroke: 'rgba(196,127,86,.72)', idleStroke: 'rgba(94,140,119,.32)',
      warnDot: '#cf7f55', selText: '#f7fbf8', idleText: '#31473c', selBar: 'rgba(255,255,255,.85)', idleBar: 'rgba(94,140,119,.65)', handle: 'rgba(255,255,255,.72)',
      issueFill: 'rgba(246,228,224,.95)', issueHover: 'rgba(249,235,231,.99)', issueSel1: '#ba8a80', issueSel2: '#9d6f66', issueStroke: 'rgba(158,96,86,.55)', issueDot: '#b47a6e', issueText: '#5b3d37',
      snapPlayhead: 'rgba(180,90,73,.72)', snapCue: 'rgba(72,132,104,.72)', playhead: '#b45a49',
      marqueeFill: 'rgba(94,140,119,.12)', marqueeStroke: 'rgba(94,140,119,.82)',
    };
  }
  drawTimeline() {
    if (!this.isOpen() || !this.ctx) return;
    const ctx = this.ctx, w = this.cw, h = this.ch;
    if (!w || !h) return;
    const st = this.view.start, pps = this.view.pps;
    const D = this.duration;
    const m = this._layoutMetrics();
    const C = this._timelinePalette();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    // 刻度
    const { major, minor } = this._tickSpec();
    const endT = st + w / pps;
    ctx.font = '500 10.5px "Cangjie Sans", "Microsoft YaHei", sans-serif';
    ctx.textBaseline = 'middle';
    const startMinor = Math.floor(st / minor) * minor;
    ctx.strokeStyle = C.tickMinor;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let t = startMinor; t <= endT + minor; t += minor) {
      const x = Math.round((t - st) * pps) + 0.5;
      if (x < 4 || x > w - 4) continue;
      ctx.moveTo(x, m.rulerH - 5); ctx.lineTo(x, m.rulerH);
    }
    ctx.stroke();
    const startMajor = Math.floor(st / major) * major;
    for (let t = startMajor; t <= endT + major; t += major) {
      const x = Math.round((t - st) * pps) + 0.5;
      if (x < -40 || x > w + 40) continue;
      ctx.strokeStyle = C.tickMajor;
      ctx.beginPath(); ctx.moveTo(x, m.rulerH - 10); ctx.lineTo(x, m.rulerH); ctx.stroke();
      if (x >= 2 && x <= w - 26) {
        ctx.fillStyle = C.tickLabel;
        ctx.textAlign = 'left';
        ctx.fillText(this._tickLabel(t, major), x + 4, 11);
      }
      // 轨道内的淡网格
      ctx.strokeStyle = C.grid;
      ctx.beginPath(); ctx.moveTo(x, m.laneTop + 1); ctx.lineTo(x, m.laneTop + m.laneH - 1); ctx.stroke();
    }
    // 轨道背景：不使用第二层轨道时只画一条轨道；使用双轨时上下两行
    for (const row of m.rows) {
      ctx.fillStyle = m.dual && row.track === 1 ? C.laneUpper : C.laneFill;
      this._roundRect(ctx, 8, row.y, w - 16, row.h, m.dual ? 11 : 14); ctx.fill();
      ctx.strokeStyle = C.laneStroke; ctx.lineWidth = 1; ctx.stroke();
      if (m.dual) {
        ctx.save();
        ctx.font = '600 9.5px "Cangjie Sans", "Microsoft YaHei", sans-serif';
        ctx.fillStyle = C.laneLabel;
        ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
        ctx.fillText(row.label, 15, row.y + row.h / 2 + 0.5);
        ctx.restore();
      }
    }
    // 轨道中央的引导线（每行一条）
    ctx.strokeStyle = C.guide;
    for (const row of m.rows) {
      const cy = (m.trackY[row.track] ?? m.bubbleY) + m.bubbleH / 2;
      ctx.beginPath(); ctx.moveTo(18, cy); ctx.lineTo(w - 18, cy); ctx.stroke();
    }

    // 气泡
    const cues = this.project.cues;
    const visibleCues = [];
    for (const cue of cues) {
      const r = this._cueRect(cue);
      if (r.x1 < -24 || r.x0 > w + 24) continue;
      visibleCues.push({ cue, r });
    }
    for (const { cue, r } of visibleCues) {
      const selected = this.selectedIds.has(cue.id);
      const hovered = this._hover && this._hover.cue.id === cue.id;
      const issue = cueHasTranslationIssue(cue);
      const x = r.x0, bw = Math.max(3, r.x1 - r.x0), y = r.y, bh = r.h;
      ctx.save();
      if (selected) {
        ctx.shadowColor = C.selShadow; ctx.shadowBlur = 10; ctx.shadowOffsetY = 3;
        const g = ctx.createLinearGradient(0, y, 0, y + bh);
        g.addColorStop(0, issue ? C.issueSel1 : C.sel1); g.addColorStop(1, issue ? C.issueSel2 : C.sel2);
        ctx.fillStyle = g;
      } else {
        ctx.shadowColor = C.hoverShadow; ctx.shadowBlur = 5; ctx.shadowOffsetY = 2;
        ctx.fillStyle = issue ? (hovered ? C.issueHover : C.issueFill) : (hovered ? C.bubbleHover : C.bubbleIdle);
      }
      this._roundRect(ctx, x, y, bw, bh, Math.min(10, bw / 2));
      ctx.fill();
      ctx.shadowColor = 'transparent'; ctx.shadowBlur = 0; ctx.shadowOffsetY = 0;
      const fast = (cue.flags || []).includes('fast');
      const hasWarn = fast || (cue.flags || []).includes('untranslated') || issue;
      ctx.lineWidth = selected ? 1.2 : 1;
      ctx.strokeStyle = selected ? (issue ? C.issueStroke : C.selStroke) : (issue ? C.issueStroke : (hasWarn ? C.warnStroke : C.idleStroke));
      ctx.stroke();
      // 文本
      if (bw >= 34) {
        ctx.save();
        this._roundRect(ctx, x + 1, y + 1, bw - 2, bh - 2, Math.min(9, (bw - 2) / 2)); ctx.clip();
        if ((issue || fast) && !selected) {
          ctx.fillStyle = issue ? C.issueDot : C.warnDot; ctx.beginPath(); ctx.arc(x + 8, y + 8, 2.3, 0, Math.PI * 2); ctx.fill();
        }
        ctx.font = `${selected ? 650 : 550} 11.5px "Cangjie Sans", "Microsoft YaHei", sans-serif`;
        ctx.textBaseline = 'middle'; ctx.textAlign = 'left';
        const label = String(cue.text || '（空）').replace(/\n/g, ' ');
        const padL = (hasWarn ? 12 : 9), padR = 9;
        const maxW = bw - padL - padR;
        let txt = label;
        if (ctx.measureText(txt).width > maxW) {
          while (txt.length > 1 && ctx.measureText(txt + '…').width > maxW) txt = txt.slice(0, -1);
          txt = txt.replace(/\s+$/, '') + '…';
        }
        ctx.fillStyle = selected ? C.selText : (issue ? C.issueText : C.idleText);
        ctx.fillText(txt, x + padL, y + bh / 2 + 0.5);
        ctx.restore();
      } else {
        ctx.fillStyle = selected ? C.selBar : (issue ? C.issueText : C.idleBar);
        ctx.fillRect(x + Math.max(1, (bw - 2) / 2), y + 10, Math.min(2, bw), bh - 20);
      }
      // 选中气泡的两侧手柄
      if (selected && bw >= 22) {
        ctx.fillStyle = C.handle;
        this._roundRect(ctx, x + 3, y + bh / 2 - 8, 2.6, 16, 1.3); ctx.fill();
        this._roundRect(ctx, x + bw - 5.6, y + bh / 2 - 8, 2.6, 16, 1.3); ctx.fill();
      }
      ctx.restore();
    }
    // 吸附参考线（拖动时显示：贴齐固定光标或其他字幕边缘）
    const drag = this._drag;
    if (drag && drag.snapAt != null) {
      const sx = (drag.snapAt - st) * pps;
      if (sx >= -2 && sx <= w + 2) {
        ctx.save();
        ctx.strokeStyle = drag.snapLabel === 'playhead' ? C.snapPlayhead : C.snapCue;
        ctx.lineWidth = 1.2; ctx.setLineDash([4, 4]);
        ctx.beginPath(); ctx.moveTo(sx, m.laneTop - 2); ctx.lineTo(sx, m.laneTop + m.laneH + 2); ctx.stroke();
        ctx.restore();
      }
    }
    // 框选矩形
    if (drag && drag.mode === 'marquee') {
      const mx = Math.min(drag.startX, drag.curX), my = Math.min(drag.startY, drag.curY);
      const mw = Math.abs(drag.curX - drag.startX), mh = Math.abs(drag.curY - drag.startY);
      ctx.save();
      ctx.fillStyle = C.marqueeFill; ctx.strokeStyle = C.marqueeStroke; ctx.lineWidth = 1; ctx.setLineDash([5, 4]);
      ctx.fillRect(mx, my, mw, mh); ctx.strokeRect(mx + 0.5, my + 0.5, Math.max(0, mw - 1), Math.max(0, mh - 1));
      ctx.restore();
    }
    // 播放头（固定光标）：拖动字幕时保持不变
    const tNow = this.getTime();
    const px = (tNow - st) * pps;
    if (px >= -2 && px <= w + 2) {
      ctx.save();
      ctx.strokeStyle = C.playhead; ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.moveTo(Math.round(px) + 0.5, 2); ctx.lineTo(Math.round(px) + 0.5, m.laneTop + m.laneH + 4); ctx.stroke();
      ctx.fillStyle = C.playhead;
      ctx.beginPath();
      ctx.moveTo(px - 5.5, 0); ctx.lineTo(px + 5.5, 0); ctx.lineTo(px + 5.5, 5); ctx.lineTo(px, 10); ctx.lineTo(px - 5.5, 5); ctx.closePath(); ctx.fill();
      ctx.restore();
    }
    if (this.els && this.els.tlEmpty) this.els.tlEmpty.hidden = cues.length > 0;
  }

  /* ----------------------------- 时间轴交互 ----------------------------- */
  _eventPos(e) {
    const rect = this.els.canvas.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  }
  _hitTest(x, y) {
    if (!this.project) return null;
    const cues = this.project.cues;
    // 1) 严格命中：气泡实际矩形内（逆序保证上层绘制/后绘制的优先）
    let hitCue = null, hitR = null;
    for (let i = cues.length - 1; i >= 0; i--) {
      const cue = cues[i]; const r = this._cueRect(cue);
      if (x >= r.x0 && x <= r.x1 && y >= r.y && y <= r.y + r.h) { hitCue = cue; hitR = r; break; }
    }
    // 2) 落在气泡空隙附近时，允许 ±3px 横向、±4px 纵向容差
    if (!hitCue) {
      let best = Infinity;
      for (let i = cues.length - 1; i >= 0; i--) {
        const cue = cues[i]; const r = this._cueRect(cue);
        const dx = x < r.x0 ? r.x0 - x : (x > r.x1 ? x - r.x1 : 0);
        const dy = y < r.y ? r.y - y : (y > r.y + r.h ? y - (r.y + r.h) : 0);
        if (dx <= 3 && dy <= 4) {
          const dist = dx + dy;
          if (dist < best) { best = dist; hitCue = cue; hitR = r; }
        }
      }
    }
    if (!hitCue) return null;
    return { cue: hitCue, part: this._hitPart(hitCue, x, hitR) };
  }
  _hitPart(cue, x, r) {
    const edge = Math.min(8, Math.max(3.5, r.w * 0.28));
    if (r.w >= 10) {
      if (x <= r.x0 + edge) return 'left';
      if (x >= r.x1 - edge) return 'right';
      return 'body';
    }
    return x < (r.x0 + r.x1) / 2 ? 'left' : 'right';
  }
  _timeAtX(x) { return this.view.start + x / this.view.pps; }
  _snapTime(t, excludeCue, includePlayhead = true) {
    if (!this.snapEnabled) return { t, target: null, label: '' };
    const threshold = 8 / this.view.pps;
    let best = t, bestD = threshold + 1e-9, bestTarget = null, label = '';
    const consider = (v, lab) => {
      if (!Number.isFinite(v)) return;
      const d = Math.abs(v - t);
      if (d <= bestD) { bestD = d; best = v; bestTarget = v; label = lab; }
    };
    if (includePlayhead) consider(this.getTime(), 'playhead');
    const track = this._cueTrack(excludeCue), gap = 0.03;
    for (const c of this.project.cues) {
      if (c === excludeCue) continue;
      if (this._cueTrack(c) === track) { consider(c.start - gap, 'cue'); consider(c.end + gap, 'cue'); }
      else { consider(c.start, 'cue'); consider(c.end, 'cue'); }
    }
    return { t: best, target: bestTarget, label };
  }
  /** 整条平移的吸附：字幕起点或终点靠近固定光标/其他字幕边缘时贴齐。 */
  _snapMove(d, rawStart, dur, targetTrack) {
    if (!this.snapEnabled) return { start: rawStart, target: null, label: '' };
    const threshold = 8 / this.view.pps;
    let bestDelta = 0, bestD = threshold + 1e-9, bestTarget = null, label = '';
    const consider = (delta, targetTime, lab) => {
      if (!Number.isFinite(delta)) return;
      const ad = Math.abs(delta);
      if (ad <= bestD) { bestD = ad; bestDelta = delta; bestTarget = targetTime; label = lab; }
    };
    const ph = this.getTime();
    consider(ph - rawStart, ph, 'playhead');
    consider(ph - (rawStart + dur), ph, 'playhead');
    const gap = 0.03;
    for (let j = 0; j < this.project.cues.length; j++) {
      if (j === d.index) continue;
      const os = d.origStarts[j], oe = d.origEnds[j];
      if (d.origTracks[j] === targetTrack) {
        if (os < d.origStart - 1e-6) consider((oe + gap) - rawStart, oe + gap, 'cue'); // 贴到前一条后面
        else if (os > d.origStart + 1e-6) consider((os - gap) - (rawStart + dur), os - gap, 'cue'); // 贴到下一条前面
      } else {
        consider(os - rawStart, os, 'cue'); consider(os - (rawStart + dur), os, 'cue');
        consider(oe - rawStart, oe, 'cue'); consider(oe - (rawStart + dur), oe, 'cue');
      }
    }
    return { start: rawStart + bestDelta, target: bestTarget, label };
  }
  _prevCueOf(cue) {
    let prev = null; const track = this._cueTrack(cue);
    for (const c of this.project.cues) {
      if (c === cue || this._cueTrack(c) !== track) continue;
      if (c.start < cue.start - 1e-6 && (!prev || c.start > prev.start)) prev = c;
    }
    return prev;
  }
  _nextCueOf(cue) {
    let next = null; const track = this._cueTrack(cue);
    for (const c of this.project.cues) {
      if (c === cue || this._cueTrack(c) !== track) continue;
      if (c.start > cue.start + 1e-6 && (!next || c.start < next.start)) next = c;
    }
    return next;
  }
  _clampCueTimes(cue) {
    const prev = this._prevCueOf(cue), next = this._nextCueOf(cue);
    cue.start = Math.max(0, round3(cue.start));
    cue.end = Math.min(this.duration + 0.5, round3(cue.end));
    if (prev && cue.start < prev.end + 0.02) cue.start = round3(prev.end + 0.03);
    if (next && cue.end > next.start - 0.02) cue.end = round3(next.start - 0.03);
    if (cue.end < cue.start + MIN_CUE_DUR) cue.end = round3(cue.start + MIN_CUE_DUR);
  }
  _refreshLeadUI() {
    if (this.els && this.els.lead && this.project) this.els.lead.value = String(Math.round((Number(this.project.leadSeconds) || 0) * 100) / 100);
  }
  /** 调整当前项目所有字幕的整体提前量：入点/出点同步提前/恢复，显示时长不变；默认 0 秒。 */
  setSubtitleLead(raw) {
    if (!this.project) return;
    const L = Math.min(5, Math.max(0, Math.round((Number(raw) || 0) * 100) / 100));
    const cur = Math.min(5, Math.max(0, Number(this.project.leadApplied ?? this.project.leadSeconds ?? 0)));
    const oldReq = Number(this.project.leadSeconds) || 0;
    if (Math.abs(L - oldReq) < 1e-9 && Math.abs(L - cur) < 1e-9) { this._refreshLeadUI(); return; }
    const cues = this.project.cues || [];
    const minStart = cues.length ? Math.min(...cues.map(c => Math.max(0, Number(c.start) || 0))) : 0;
    const targetApplied = Math.min(L, cur + minStart);
    const shiftEarlier = targetApplied - cur; // >0: 全部提前；<0: 恢复推后
    if (Math.abs(shiftEarlier) > 1e-9 && cues.length) {
      this.pushHistory();
      for (const c of cues) {
        c.start = round3(Math.max(0, (Number(c.start) || 0) - shiftEarlier));
        c.end = round3(Math.max(c.start + MIN_CUE_DUR, (Number(c.end) || 0) - shiftEarlier));
      }
      this.project.leadApplied = Math.round(targetApplied * 1000) / 1000;
    } else if (L === 0) {
      this.project.leadApplied = 0;
    }
    this.project.leadSeconds = L;
    this._refreshLeadUI();
    this.markDirty();
    this.updatePreviewOverlay();
    this.drawTimeline();
    this.renderInspector(true);
    if (L === 0) this.toast('字幕提前量已设为 0.00 秒（按正常说话时间显示）', 'info');
    else if (targetApplied + 0.005 < L) this.toast(`字幕提前量设为 ${L.toFixed(2)} 秒；受最早入点限制，全片实际统一提前 ${targetApplied.toFixed(2)} 秒`, 'info');
    else this.toast(`字幕已整体提前 ${L.toFixed(2)} 秒出现`, 'check');
  }
  _isZoomed() { return this.view.pps * this.duration > this.cw + 1.5; }
  /** 点击模式拖动光标：靠近/越过时间轴最左/最右边时自动持续滚动时间轴（并在滚动过程中同步移动光标时间）。 */
  _stopScrubAutoScroll() {
    if (this._scrubAuto && this._scrubAuto.raf) { try { cancelAnimationFrame(this._scrubAuto.raf); } catch { /* ignore */ } }
    this._scrubAuto = null;
  }
  _updateScrubAutoScroll(x) {
    if (!this._drag || this._drag.mode !== 'scrub') { this._stopScrubAutoScroll(); return; }
    const w = this.cw || this.els.canvas.clientWidth || 1;
    const edge = Math.min(34, Math.max(18, w * 0.035));
    let dir = 0, depth = 0;
    if (x <= edge) { dir = -1; depth = clamp((edge - Math.max(-80, x)) / edge, 0.15, 1.4); }
    else if (x >= w - edge) { dir = 1; depth = clamp((Math.min(w + 80, x) - (w - edge)) / edge, 0.15, 1.4); }
    if (!dir) { this._stopScrubAutoScroll(); return; }
    const speed = (180 + 620 * depth); // 像素/秒：越靠近/越过边缘越快
    if (!this._scrubAuto) this._scrubAuto = { raf: null, last: 0 };
    this._scrubAuto.dir = dir; this._scrubAuto.speed = speed; this._scrubAuto.x = x;
    if (!this._scrubAuto.raf) {
      this._scrubAuto.last = 0;
      this._scrubAuto.raf = requestAnimationFrame(ts => this._scrubAutoTick(ts));
    }
  }
  _scrubAutoTick(ts) {
    const a = this._scrubAuto, d = this._drag;
    if (!a || !d || d.mode !== 'scrub') { this._stopScrubAutoScroll(); return; }
    if (!a.dir) { a.raf = null; return; }
    const dt = a.last ? Math.min(0.05, Math.max(0.001, (ts - a.last) / 1000)) : 0.016;
    a.last = ts;
    const before = this.view.start;
    this.view.start += (a.dir * a.speed * dt) / Math.max(0.001, this.view.pps);
    this._clampView();
    if (Math.abs(this.view.start - before) > 1e-9) {
      this._updateScrollbar();
      const t = clamp(this._timeAtX(a.x), 0, Math.max(0, this.duration - 0.001));
      d.moved = true;
      this.seekTo(t);
      this.drawTimeline();
    }
    a.raf = requestAnimationFrame(ts2 => this._scrubAutoTick(ts2));
  }
  _onCanvasDown(e) {
    if (e.button === 1) {
      e.preventDefault();
      this._drag = { mode: 'pan', startX: e.clientX, startView: this.view.start };
      try { this.els.canvas.setPointerCapture(e.pointerId); } catch { /* ignore */ }
      this.els.canvas.style.cursor = 'grabbing';
      return;
    }
    if (e.button !== 0) return;
    e.preventDefault();
    const { x, y } = this._eventPos(e);
    const hit = this._hitTest(x, y);
    try { this.els.canvas.setPointerCapture(e.pointerId); } catch { /* ignore */ }
    if (hit && (e.ctrlKey || e.metaKey)) {
      // Ctrl / Cmd + 点击字幕泡：连续多选 / 取消某一条，不进入拖动
      this.selectCue(hit.cue.id, { seek: false, toggle: true });
      try { this.els.canvas.releasePointerCapture(e.pointerId); } catch { /* ignore */ }
      return;
    }
    if (this.timelineTool === 'pan') {
      // 拖拽模式（类似剪映抓手工具）：按住拖动平移时间轴；未拖动的单击仍然可选中气泡/设置光标
      this._drag = { mode: 'panClick', pointerId: e.pointerId, startX: e.clientX, startY: e.clientY, startView: this.view.start, downX: x, downHit: hit, moved: false };
      this.els.canvas.style.cursor = 'grabbing';
      return;
    }
    if (hit) {
      const { cue, part } = hit;
      // 点击/抓取字幕泡不再移动播放头（固定光标位置不变），只选中字幕
      if (this.selectedId !== cue.id || this.editMode !== 'single' || this.selectedIds.size !== 1) this.selectCue(cue.id, { seek: false, fromCanvas: true });
      try { this.video.pause(); } catch { /* ignore */ }
      const cues = this.project.cues;
      const origTrack = this._cueTrack(cue);
      this._drag = {
        mode: part === 'left' ? 'trimL' : part === 'right' ? 'trimR' : 'move',
        cue, startX: e.clientX, startY: e.clientY, origStart: cue.start, origEnd: cue.end,
        index: cues.indexOf(cue),
        origStarts: cues.map(c => c.start), origEnds: cues.map(c => c.end), origTracks: cues.map(c => this._cueTrack(c)),
        origTrack, trackTarget: origTrack, dualAtStart: this._isDualTrack(),
        snapAt: null, snapLabel: '',
        moved: false, historyPushed: false, pointerId: e.pointerId,
      };
      this.els.canvas.style.cursor = part === 'move' ? 'grabbing' : 'ew-resize';
      return;
    }
    // 点击模式：在轨道空白区域按下可拖出选框（多选字幕）；未拖动的单击/标尺拖动仍定位固定光标
    const lm = this._layoutMetrics();
    if (y >= lm.laneTop - 2) {
      this._drag = {
        mode: 'marqueeCandidate', pointerId: e.pointerId, startX: x, startY: y, downX: x, downY: y,
        curX: x, curY: y, additive: !!(e.ctrlKey || e.metaKey), pre: new Set(this.selectedIds), moved: false,
      };
      this.els.canvas.style.cursor = 'crosshair';
      return;
    }
    const t = clamp(this._timeAtX(x), 0, Math.max(0, this.duration - 0.001));
    if (this.video && !this.video.paused) { try { this.video.pause(); } catch { /* ignore */ } }
    if (this.selectedIds.size) this.selectCue(null);
    this.seekTo(t);
    this._drag = { mode: 'scrub', pointerId: e.pointerId, startX: e.clientX, moved: false };
    this._stopScrubAutoScroll();
    this.els.canvas.style.cursor = 'ew-resize';
  }
  _onCanvasMove(e) {
    const pos = this._eventPos(e);
    if (!this._drag) {
      const hit = this._hitTest(pos.x, pos.y);
      const changed = (hit ? hit.cue.id + hit.part : '') !== (this._hover ? this._hover.cue.id + this._hover.part : '');
      this._hover = hit;
      if (this.timelineTool === 'pan') this.els.canvas.style.cursor = 'grab';
      else if (hit) this.els.canvas.style.cursor = hit.part === 'body' ? 'grab' : 'ew-resize';
      else this.els.canvas.style.cursor = 'default';
      if (changed) this.drawTimeline();
      return;
    }
    const d = this._drag;
    if (d.mode === 'marqueeCandidate' || d.mode === 'marquee') {
      const dx = pos.x - d.startX, dy = pos.y - d.startY;
      if (!d.moved && Math.abs(dx) < 4 && Math.abs(dy) < 4) return;
      d.moved = true; d.mode = 'marquee'; d.curX = pos.x; d.curY = pos.y;
      const x0 = Math.min(d.startX, pos.x), x1 = Math.max(d.startX, pos.x);
      const y0 = Math.min(d.startY, pos.y), y1 = Math.max(d.startY, pos.y);
      const hitIds = [];
      for (const c of this.project.cues) {
        const r = this._cueRect(c);
        if (r.x1 >= x0 && r.x0 <= x1 && (r.y + r.h) >= y0 && r.y <= y1) hitIds.push(c.id);
      }
      const next = new Set(d.additive ? d.pre : []);
      for (const id of hitIds) next.add(id);
      this._applySelection(next, hitIds[0] || null);
      if (this.selectedIds.size) this.editMode = 'single';
      this.els.canvas.style.cursor = 'crosshair';
      this.drawTimeline();
      return;
    }
    if (d.mode === 'pan') {
      const dx = e.clientX - d.startX;
      this.view.start = d.startView - dx / this.view.pps;
      this._clampView(); this._updateScrollbar(); this.drawTimeline();
      return;
    }
    if (d.mode === 'panClick') {
      const dx = e.clientX - d.startX, dy = e.clientY - d.startY;
      if (!d.moved && Math.abs(dx) < 4 && Math.abs(dy) < 4) return;
      d.moved = true;
      this.els.canvas.style.cursor = 'grabbing';
      this.view.start = d.startView - dx / this.view.pps;
      this._clampView(); this._updateScrollbar(); this.drawTimeline();
      return;
    }
    if (d.mode === 'scrub') {
      d.moved = true;
      const t = clamp(this._timeAtX(pos.x), 0, Math.max(0, this.duration - 0.001));
      this.seekTo(t);
      this._updateScrubAutoScroll(pos.x);
      return;
    }
    // move / trimL / trimR
    const dx = e.clientX - d.startX;
    if (!d.moved && Math.abs(dx) < 3 && Math.abs(e.clientY - d.startY) < 3) return;
    if (!d.historyPushed) { this.pushHistory(); d.historyPushed = true; }
    const cue = d.cue;
    const dt = dx / this.view.pps;
    let newStart = d.origStart, newEnd = d.origEnd;
    if (d.mode === 'move') {
      // 垂直方向决定轨道：下层(0)/上层(1)；单轨时向上拖即可切出上层轨道
      const laneTop = 34, laneH = Math.max(70, (this.ch || 156) - laneTop - 8);
      const rel = clamp((pos.y - laneTop) / laneH, 0, 1);
      if (d.dualAtStart) {
        const tt = rel < 0.5 ? 1 : 0;
        if (tt === 1) d.dualAtStart = true;
        d.trackTarget = tt;
      } else if (rel < 0.36) {
        d.trackTarget = 1; d.dualAtStart = true;
      } else {
        d.trackTarget = 0;
      }
      // 整条平移：同轨道内不重叠（相邻字幕联动推开）；不同轨道之间允许时间重叠
      const dur = d.origEnd - d.origStart;
      const cues = this.project.cues;
      const targetTrack = d.trackTarget;
      const gap = 0.03;
      const maxEndAll = this.duration + 0.45;
      // 先把其他字幕恢复到本次拖拽开始时的位置，避免来回切换轨道时残留旧的推挤
      for (let j = 0; j < cues.length; j++) {
        if (j === d.index) continue;
        cues[j].start = round3(d.origStarts[j]);
        cues[j].end = round3(d.origEnds[j]);
      }
      const raw = clamp(d.origStart + dt, 0, Math.max(0, maxEndAll - dur));
      const snap = this._snapMove(d, raw, dur, targetTrack);
      let ns = clamp(snap.start, 0, Math.max(0, maxEndAll - dur));
      if (snap.target != null && Math.abs(ns - snap.start) < 1e-6) { d.snapAt = snap.target; d.snapLabel = snap.label; }
      else { d.snapAt = null; d.snapLabel = ''; }
      let delta = ns - d.origStart;
      const sameIdx = [];
      for (let j = 0; j < cues.length; j++) if (j !== d.index && d.origTracks[j] === targetTrack) sameIdx.push(j);
      sameIdx.sort((a, b) => d.origStarts[a] - d.origStarts[b]);
      if (delta > 0) {
        const following = sameIdx.filter(j => d.origStarts[j] > d.origStart + 1e-6);
        if (following.length) {
          const first = following[0];
          const lastSame = sameIdx[sameIdx.length - 1];
          let excess = Math.max(0, (ns + dur + gap) - d.origStarts[first]);
          const slack = Math.max(0, maxEndAll - d.origEnds[lastSame]);
          if (excess > slack) {
            delta -= (excess - slack);
            ns = d.origStart + delta;
            excess = Math.max(0, (ns + dur + gap) - d.origStarts[first]);
          }
          for (const j of following) {
            cues[j].start = round3(d.origStarts[j] + excess);
            cues[j].end = round3(d.origEnds[j] + excess);
          }
        }
      } else if (delta < 0) {
        ns = Math.max(0, ns);
        const preceding = sameIdx.filter(j => d.origStarts[j] < d.origStart - 1e-6);
        if (preceding.length) {
          const door = preceding[preceding.length - 1];
          const firstSame = sameIdx[0];
          let excess = Math.max(0, (d.origEnds[door] + gap) - ns);
          const slack = Math.max(0, d.origStarts[firstSame]);
          if (excess > slack) {
            delta += (excess - slack);
            ns = Math.max(0, d.origStart + delta);
            excess = Math.max(0, (d.origEnds[door] + gap) - ns);
          }
          for (const j of preceding) {
            cues[j].start = round3(Math.max(0, d.origStarts[j] - excess));
            cues[j].end = round3(d.origEnds[j] - excess);
          }
        }
      }
      newStart = Math.max(0, ns);
      newEnd = newStart + dur;
      cue.track = targetTrack;
    } else if (d.mode === 'trimL') {
      const prev = this._prevCueOf(cue), next = this._nextCueOf(cue);
      const minStart = prev ? prev.end + 0.03 : 0;
      const maxStart = cue.end - MIN_CUE_DUR;
      let ns = clamp(d.origStart + dt, minStart, maxStart);
      const snapped = this._snapTime(ns, cue, true);
      const st = clamp(snapped.t, minStart, Math.max(minStart, maxStart));
      if (snapped.target != null && Math.abs(st - snapped.t) < 1e-6) { d.snapAt = snapped.target; d.snapLabel = snapped.label; }
      else { d.snapAt = null; d.snapLabel = ''; }
      newStart = clamp(st, minStart, Math.max(minStart, maxStart));
      newEnd = cue.end;
      void next;
    } else if (d.mode === 'trimR') {
      const next = this._nextCueOf(cue);
      const minEnd = cue.start + MIN_CUE_DUR;
      const maxEnd = next ? next.start - 0.03 : this.duration + 0.5;
      let ne = clamp(d.origEnd + dt, minEnd, maxEnd);
      const snapped = this._snapTime(ne, cue, true);
      const st = clamp(snapped.t, minEnd, Math.max(minEnd, maxEnd));
      if (snapped.target != null && Math.abs(st - snapped.t) < 1e-6) { d.snapAt = snapped.target; d.snapLabel = snapped.label; }
      else { d.snapAt = null; d.snapLabel = ''; }
      newEnd = clamp(st, minEnd, Math.max(minEnd, maxEnd));
      newStart = cue.start;
    }
    d.moved = true;
    cue.start = round3(newStart); cue.end = round3(newEnd);
    this.refreshCueMetrics(cue);
    this.updatePreviewOverlay();
    this.drawTimeline();
    this.syncInspectorMeta();
    // 拖拽提示（不改变固定光标/播放头）
    const tip = this.els.tip;
    tip.hidden = false;
    const snapHtml = d.snapAt != null ? `<span class="tip-snap">${d.snapLabel === 'playhead' ? '已吸附固定光标' : '已吸附字幕边缘'}</span>` : '';
    const trackHtml = (d.mode === 'move' && d.trackTarget === 1) ? '<span class="tip-snap">上层轨道</span>' : '';
    tip.innerHTML = `<b>${timecode(cue.start)}</b><span>→</span><b>${timecode(cue.end)}</b><span class="tip-dur">${(cue.end - cue.start).toFixed(2)}s</span>${snapHtml}${trackHtml}`;
    const tw = tip.offsetWidth || 190;
    tip.style.left = `${clamp(pos.x + 14, 8, this.cw - tw - 8)}px`;
    tip.style.top = `${clamp(pos.y - 40, 4, this.ch - 30)}px`;
  }
  _onCanvasUp(e) {
    const d = this._drag;
    if (!d) return;
    this._stopScrubAutoScroll();
    this._drag = null;
    try { this.els.canvas.releasePointerCapture(e.pointerId); } catch { /* ignore */ }
    if (this.els.tip) this.els.tip.hidden = true;
    this.els.canvas.style.cursor = this.timelineTool === 'pan' ? 'grab' : (this._hover ? (this._hover.part === 'body' ? 'grab' : 'ew-resize') : 'default');
    if (d.mode === 'marqueeCandidate' || d.mode === 'marquee') {
      if (!d.moved) {
        // 轨道空白处的单击：和以前一样定位固定光标并清空选择
        const t = clamp(this._timeAtX(d.downX), 0, Math.max(0, this.duration - 0.001));
        try { this.video && this.video.pause(); } catch { /* ignore */ }
        if (this.selectedIds.size) this.selectCue(null);
        this.seekTo(t);
        this.drawTimeline();
      } else {
        this._textHist = false; this._styleHist = false;
        this.renderInspector();
        this.drawTimeline();
      }
      return;
    }
    if (d.mode === 'pan') { this.drawTimeline(); return; }
    if (d.mode === 'panClick') {
      if (d.moved) { this.drawTimeline(); return; }
      // 拖拽模式下没有拖动：单击气泡仍可选中，单击空白/标尺仍可固定光标
      if (d.downHit) {
        if (this.selectedId !== d.downHit.cue.id || this.editMode !== 'single' || this.selectedIds.size !== 1) this.selectCue(d.downHit.cue.id, { seek: false });
        this.drawTimeline();
      } else {
        const t = clamp(this._timeAtX(d.downX), 0, Math.max(0, this.duration - 0.001));
        try { this.video && this.video.pause(); } catch { /* ignore */ }
        if (this.selectedIds.size) this.selectCue(null);
        this.seekTo(t);
      }
      return;
    }
    if (d.mode === 'scrub') { this.drawTimeline(); return; } // 光标固定后保持暂停
    if (d.moved) {
      this.refreshCueMetrics(d.cue);
      this.markDirty();
      if (d.mode === 'move' && d.trackTarget === 1 && !this._dualHintShown && this.project.cues.some(c => this._cueTrack(c) === 1)) {
        this._dualHintShown = true;
        this.toast('已启用双轨：上层轨道可与下层轨道时间重叠；预览会同时显示两条字幕，可分别拖动调整位置', 'info');
      }
      this.renderInspector(true);
      this.drawTimeline();
      this.syncPositionUI();
    } else {
      this.drawTimeline();
    }
  }
  _onWheel(e) {
    e.preventDefault();
    const pos = this._eventPos(e);
    if (e.ctrlKey || e.metaKey) {
      const factor = Math.pow(1.0018, -e.deltaY);
      this._setZoom(this.view.pps * factor, pos.x);
    } else {
      const dx = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
      this.view.start += dx / this.view.pps;
      this._clampView(); this._updateScrollbar(); this.drawTimeline();
    }
  }
  _onScrollbarDown(e) {
    const sb = this.els.scrollbar, th = this.els.scrollThumb;
    const rect = sb.getBoundingClientRect();
    const D = this.duration, vis = this.cw / this.view.pps;
    if (vis >= D) return;
    const trackW = rect.width, thumbW = th.getBoundingClientRect().width;
    const x = e.clientX - rect.left;
    if (e.target !== th) {
      // 点击轨道空白：把滑块中心移到点击处
      const ratio = clamp((x - thumbW / 2) / Math.max(1, trackW - thumbW), 0, 1);
      this.view.start = ratio * (D - vis); this._clampView(); this.drawTimeline();
    }
    this._sbDrag = { startX: e.clientX, startView: this.view.start, trackW, thumbW };
    try { sb.setPointerCapture(e.pointerId); } catch { /* ignore */ }
  }
  _onScrollbarMove(e) {
    const d = this._sbDrag; if (!d) return;
    const D = this.duration, vis = this.cw / this.view.pps;
    const ratio = (e.clientX - d.startX) / Math.max(1, d.trackW - d.thumbW);
    this.view.start = d.startView + ratio * (D - vis);
    this._clampView(); this._updateScrollbar(); this.drawTimeline();
  }

  /* ----------------------------- 选择与属性 ----------------------------- */
  /** 定位并选中第一条翻译异常字幕，便于弹窗中的“查看异常字幕”直接跳转。 */
  focusFirstAnomaly() {
    if (!this.project) return false;
    const cue = this.project.cues.find(cueHasTranslationIssue);
    if (!cue) return false;
    this.selectCue(cue.id, { seek: true });
    this._ensureCueVisible(cue);
    this.updatePreviewOverlay(); this.drawTimeline();
    return true;
  }
    selectCue(id, opts = {}) {
    if (id && !this.project.cues.some(c => c.id === id)) return;
    if (id && this.editMode === 'global' && !opts.toggle) {
      // 统一修改状态下点击字幕泡/预览字幕：不切换到「单独修改」，只把当前统一修改行切到该字幕所在行。
      const cue = this.project.cues.find(c => c.id === id);
      this._applySelection([id], id);
      this.globalTrack = this._cueTrack(cue);
      this._textHist = false; this._styleHist = false;
      if (!opts.silent) this.renderInspector();
      this.drawTimeline();
      return;
    }
    if (id && opts.toggle) {
      // Ctrl / Cmd + 点击：在当前多选集合中连续加入或移除
      const next = new Set(this.selectedIds);
      if (next.has(id)) next.delete(id); else next.add(id);
      this._applySelection(next, next.has(id) ? id : null);
      if (this.selectedIds.size) this.editMode = 'single';
      this._textHist = false; this._styleHist = false;
      if (!opts.silent) this.renderInspector();
      this.drawTimeline();
      return;
    }
    this._applySelection(id ? [id] : [], id || null);
    if (id) this.editMode = 'single'; // 点选字幕气泡自动进入「单独修改」
    this._textHist = false; this._styleHist = false;
    if (!opts.silent) this.renderInspector();
    if (id) {
      const cue = this.currentCue();
      if (opts.seek && cue) this.seekTo(cue.start);
    }
    this.drawTimeline();
  }
  selectAllCues() {
    if (!this.project || !this.project.cues.length) return;
    const ids = this.project.cues.map(c => c.id);
    this._applySelection(ids, ids[0]);
    this.editMode = 'single';
    this._textHist = false; this._styleHist = false;
    this.renderInspector();
    this.drawTimeline();
    this.updatePreviewOverlay();
    this.toast(`已全选 ${ids.length} 条字幕，可在右侧「单独修改」批量修改参数`, 'info');
  }
  navigateCue(dir) {
    const cues = this.project.cues;
    if (!cues.length) return;
    let idx = this.selectedId ? cues.findIndex(c => c.id === this.selectedId) : -1;
    idx = clamp(idx + dir, 0, cues.length - 1);
    const cue = cues[idx];
    // 固定光标：键盘切换字幕时只选中，不移动播放头
    this.selectCue(cue.id, { seek: false });
    this._ensureCueVisible(cue);
  }
  _ensureCueVisible(cue) {
    const vis = this.cw / this.view.pps;
    if (cue.start < this.view.start + vis * 0.03 || cue.end > this.view.start + vis * 0.97) {
      this.view.start = clamp(cue.start - vis * 0.15, 0, Math.max(0, this.duration - vis));
      this._updateScrollbar(); this.drawTimeline();
    }
  }
  _renderInspectorHeader(cue) {
    const cues = this.project.cues;
    const idx = cue ? cues.indexOf(cue) : -1;
    if (!cue) return `<div class="insp-head"><div><div class="insp-kicker">项目默认样式</div><h2 class="insp-title">默认样式</h2></div><span class="insp-scope-pill">全部字幕</span></div>`;
    return `<div class="insp-head"><div><div class="insp-kicker">字幕属性</div><h2 class="insp-title">第 ${idx + 1} / ${cues.length} 条</h2></div>
      <div class="insp-nav">
        <button type="button" class="icon-btn" data-ed-nav="-1" title="上一条字幕" aria-label="上一条字幕" ${idx <= 0 ? 'disabled' : ''}>${this.icon('chevronRight', 15)}</button>
        <button type="button" class="icon-btn" data-ed-nav="1" title="下一条字幕" aria-label="下一条字幕" ${idx >= cues.length - 1 ? 'disabled' : ''}>${this.icon('chevronRight', 15)}</button>
      </div></div>`;
  }
  _fieldLocked(cue, key) { return !!(cue && Array.isArray(cue.locked) && cue.locked.includes(key)); }
  _lockButtonHtml(key, label, mode) {
    if (mode !== 'single') return '';
    const cue = this.currentCue();
    if (!cue) return '';
    const locked = this._fieldLocked(cue, key);
    const tip = locked ? `已锁定：统一修改不会覆盖「${label}」（点击解锁）` : `锁定「${label}」：锁定后统一修改不会覆盖当前这条字幕的单独值`;
    return `<button type="button" class="ed-lock-btn ${locked ? 'is-locked' : ''}" data-ed-lock="${key}" title="${tip}" aria-pressed="${locked}" aria-label="锁定${label}">${this.icon('lock', 12, 1.8)}</button>`;
  }
  _styleFieldsHtml(st, mode = 'single') {
    const icon = this.icon;
    const fontList = [...(this.getFonts() || FONT_OPTIONS)];
    if (st.font && !fontList.some(o => o.id === st.font)) fontList.push({ id: st.font, label: `${st.font}（当前）` });
    const fontOpts = fontList.map(o => `<option value="${escHtml(o.id)}" ${o.id === st.font ? 'selected' : ''}>${escHtml(o.label || o.id)}</option>`).join('');
    const L = (key, label) => this._lockButtonHtml(key, label, mode);
    const btnToggle = (field, label) => `<span class="ed-toggle-wrap"><button type="button" class="ed-toggle ${st[field] ? 'is-active' : ''}" data-ed-toggle="${field}" aria-pressed="${!!st[field]}">${label}</button>${L(field, label.replace(/^[A-Z]\s*/, ''))}</span>`;
    const seg = (field, options) => `<div class="ed-seg" role="group">${options.map(o => `<button type="button" class="${String(st[field]) === String(o.value) ? 'is-active' : ''}" data-ed-seg="${field}" data-value="${o.value}">${o.label}</button>`).join('')}</div>`;
    const pos = this.effectivePosition(st);
    const px = (pos.x * 100).toFixed(1), py = (pos.y * 100).toFixed(1);
    const lockedAny = mode === 'single' && this.currentCue() && Array.isArray(this.currentCue().locked) && this.currentCue().locked.includes('position');
    return `
      <div class="insp-section">
        <div class="insp-section-title">${icon('type', 14)} 字体与尺寸</div>
        <div class="ed-field-grid">
          <div class="ed-field">
            <div class="ed-label"><label for="edFont">字幕字体</label>${L('font', '字幕字体')}</div>
            <div class="select-wrap"><select class="select ed-select" id="edFont" data-ed-style="font">${fontOpts}</select></div>
          </div>
          <div class="ed-field">
            <div class="ed-label"><span>字号</span><span class="ed-label-end"><span class="ed-val" data-ed-val="fontSize">${st.fontSize} px</span>${L('fontSize', '字号')}</span></div>
            <input type="range" class="range" data-ed-style="fontSize" data-ed-numeric="1" min="24" max="88" step="1" value="${st.fontSize}" aria-label="字号">
          </div>
          <div class="ed-field">
            <div class="ed-label"><span>描边粗细</span><span class="ed-label-end"><span class="ed-val" data-ed-val="outlineWidth">${Number(st.outlineWidth).toFixed(1)} px</span>${L('outlineWidth', '描边粗细')}</span></div>
            <input type="range" class="range" data-ed-style="outlineWidth" data-ed-numeric="1" min="0" max="10" step="0.5" value="${st.outlineWidth}" aria-label="描边粗细">
          </div>
          <div class="ed-field">
            <div class="ed-label"><span>不透明度</span><span class="ed-label-end"><span class="ed-val" data-ed-val="opacity">${Math.round(Number(st.opacity) * 100)}%</span>${L('opacity', '不透明度')}</span></div>
            <input type="range" class="range" data-ed-style="opacity" data-ed-numeric="1" min="0.3" max="1" step="0.05" value="${st.opacity}" aria-label="不透明度">
          </div>
          <div class="ed-field">
            <div class="ed-label"><span>字幕字色</span>${L('textColor', '字幕字色')}</div>
            <div class="color-field"><input type="color" data-ed-style="textColor" value="${escHtml(st.textColor)}" aria-label="字幕字色"><span class="color-hex">${escHtml(String(st.textColor).toUpperCase())}</span></div>
          </div>
          <div class="ed-field">
            <div class="ed-label"><span>描边颜色</span>${L('outlineColor', '描边颜色')}</div>
            <div class="color-field"><input type="color" data-ed-style="outlineColor" value="${escHtml(st.outlineColor)}" aria-label="描边颜色"><span class="color-hex">${escHtml(String(st.outlineColor).toUpperCase())}</span></div>
          </div>
        </div>
      </div>
      <div class="insp-section">
        <div class="insp-section-title">${icon('palette', 14)} 字形与位置</div>
        <div class="ed-style-row"><span class="ed-row-label">字形</span><div class="ed-toggle-group">${btnToggle('bold', 'B 粗体')}${btnToggle('italic', 'I 斜体')}${btnToggle('underline', 'U 下划线')}</div></div>
        <div class="ed-style-row"><span class="ed-row-label">对齐</span>${seg('align', [{ value: 'left', label: '左对齐' }, { value: 'center', label: '居中' }, { value: 'right', label: '右对齐' }])}${L('align', '对齐方式')}</div>
        <div class="ed-style-row"><span class="ed-row-label">位置</span>${seg('valign', [{ value: 'bottom', label: '底部' }, { value: 'top', label: '顶部' }])}${L('valign', '垂直位置')}</div>
        <div class="ed-pos-block" id="edPosBlock">
          <div class="ed-pos-head"><b>自由位置</b>${L('position', '自由位置')}<span>${st.posX != null && st.posY != null ? '已固定 · 可继续拖动或微调' : '自动对齐中 · 拖动预览字幕或调整数值即可固定'}</span></div>
          <div class="ed-pos-row">
            <span class="ed-pos-axis">X</span>
            <input type="range" class="range ed-pos-range" data-ed-style="posX" data-ed-numeric="1" min="0" max="100" step="0.1" value="${px}" aria-label="X 坐标（横向）">
            <span class="ed-pos-val" data-ed-val="posX">${px}%</span>
            <div class="ed-pos-num"><input type="number" data-ed-style="posX" data-ed-numeric="1" min="0" max="100" step="0.1" value="${px}" aria-label="X 坐标精细数值"><span>%</span></div>
          </div>
          <div class="ed-pos-row">
            <span class="ed-pos-axis">Y</span>
            <input type="range" class="range ed-pos-range" data-ed-style="posY" data-ed-numeric="1" min="0" max="100" step="0.1" value="${py}" aria-label="Y 坐标（纵向）">
            <span class="ed-pos-val" data-ed-val="posY">${py}%</span>
            <div class="ed-pos-num"><input type="number" data-ed-style="posY" data-ed-numeric="1" min="0" max="100" step="0.1" value="${py}" aria-label="Y 坐标精细数值"><span>%</span></div>
          </div>
          <div class="ed-pos-hint">${icon('mousePointer', 11)} ${mode === 'single' ? '0%–100%，步进 0.1%；也可以直接按住左侧预览中的字幕拖动。改动只作用于当前这一条字幕（位置可锁定）。' : mode === 'batch' ? '0%–100%，步进 0.1%；批量修改会把所选字幕全部设到该绝对位置（可撤销）。' : '统一修改时，拖动或调整位置会让本行未锁定的字幕一起等量移动（相对位移，保留各自间距）；锁定位置的字幕保持不动。'}</div>
        </div>
      </div>
      <div class="insp-section ed-fade-section">
        <div class="insp-section-title">${icon('film', 14)} 淡入淡出（两个独立功能）</div>
        <div class="ed-fade-grid">
          <div class="ed-fade-card">
            <div class="ed-fade-head"><div><b>淡入</b><span>出现时由透明渐显</span></div><span class="ed-fade-ctl">${L('fadeIn', '淡入开关')}<button type="button" class="ed-toggle ed-fade-toggle ${st.fadeIn ? 'is-active' : ''}" data-ed-toggle="fadeIn" aria-pressed="${!!st.fadeIn}">${st.fadeIn ? '已开启' : '已关闭'}</button></span></div>
            <div class="ed-fade-dur">
              <input type="range" class="range" data-ed-style="fadeInDuration" data-ed-numeric="1" min="0.05" max="5" step="0.05" value="${Number(st.fadeInDuration ?? 0.30)}" aria-label="淡入时长（秒）">
              <span class="ed-val" data-ed-val="fadeInDuration">${Number(st.fadeInDuration ?? 0.30).toFixed(2)} s</span>${L('fadeInDuration', '淡入时长')}
            </div>
          </div>
          <div class="ed-fade-card">
            <div class="ed-fade-head"><div><b>淡出</b><span>消失前逐渐变透明</span></div><span class="ed-fade-ctl">${L('fadeOut', '淡出开关')}<button type="button" class="ed-toggle ed-fade-toggle ${st.fadeOut ? 'is-active' : ''}" data-ed-toggle="fadeOut" aria-pressed="${!!st.fadeOut}">${st.fadeOut ? '已开启' : '已关闭'}</button></span></div>
            <div class="ed-fade-dur">
              <input type="range" class="range" data-ed-style="fadeOutDuration" data-ed-numeric="1" min="0.05" max="5" step="0.05" value="${Number(st.fadeOutDuration ?? 0.30)}" aria-label="淡出时长（秒）">
              <span class="ed-val" data-ed-val="fadeOutDuration">${Number(st.fadeOutDuration ?? 0.30).toFixed(2)} s</span>${L('fadeOutDuration', '淡出时长')}
            </div>
          </div>
        </div>
        <div class="ed-pos-hint">${icon('info', 11)} 淡入与淡出各自独立开关，可分别自定义 0.05–5.00 秒；关闭时该项不生效。ASS 导出会写入 \fad 标签，预览同步显示效果；SRT 格式不支持淡入淡出。</div>
      </div>`;
  }
  setEditMode(mode) {
    const next = mode === 'global' ? 'global' : mode === 'single' ? 'single' : null;
    if (next === this.editMode) return;
    if (next === 'global') {
      // 记录“选中的字幕泡那一行”：统一修改只作用于该轨道行的全部字幕，不影响另一行
      const cur = this.currentCue();
      const picked = cur || (this.selectedIds.size ? this._selectedCues()[0] : null);
      if (picked) this.globalTrack = this._cueTrack(picked);
      this.selectedId = null; this.selectedIds.clear();
    }
    if (next === 'single' && !this.currentCue() && this.project && this.project.cues.length) {
      const t = this.getTime();
      const active = this.project.cues.find(c => c.start <= t + 0.0005 && t < c.end - 0.0005);
      const target = active || this.project.cues[0];
      this.selectedId = target.id; this.selectedIds = new Set([target.id]);
    }
    this.editMode = next;
    this._textHist = false; this._styleHist = false;
    this.renderInspector();
    this.updatePreviewOverlay();
    this.drawTimeline();
  }
  _renderModeSwitchHtml() {
    const mode = this.editMode;
    return `<div class="ed-mode-switch" role="tablist" aria-label="参数修改方式">
      <button type="button" class="ed-mode-btn ${mode === 'global' ? 'is-active' : ''}" data-ed-mode="global" role="tab" aria-selected="${mode === 'global'}" title="统一修改所选字幕泡所在那一行的全部字幕；另一行不受影响">${this.icon('sliders', 14)} 统一修改</button>
      <button type="button" class="ed-mode-btn ${mode === 'single' ? 'is-active' : ''}" data-ed-mode="single" role="tab" aria-selected="${mode === 'single'}" title="修改选中的字幕；多选时可批量修改样式，每条也可单独锁定不被统一修改覆盖">${this.icon('edit', 14)} 单独修改</button>
    </div>`;
  }
  renderInspector(keepScroll = false) {
    if (!this.els) return;
    this._styleHist = false;
    const insp = this.els.inspector;
    const scrollTop = keepScroll ? insp.scrollTop : 0;
    const mode = this.editMode;
    const cue = this.currentCue();
    let html = this._renderModeSwitchHtml();
    if (!mode) {
      html += `<div class="insp-head"><div><div class="insp-kicker">字幕参数</div><h2 class="insp-title">选择修改方式</h2></div></div>
        <div class="ed-mode-empty">${this.icon('sliders', 22, 1.45)}<b>统一修改（按行）</b><span>先在时间轨道或预览中选中一条字幕，再点「统一修改」，只会修改<strong>这条字幕所在那一行</strong>的全部字幕，另一行完全不受影响；也可在统一修改面板内切换上层/下层。修改会覆盖该行中所有<strong>未锁定</strong>的单独参数。</span><b>单独修改</b><span>选中一条或多条字幕，只调整选中的字幕文字、时间与样式，并可用锁图标保护个别参数不被统一修改覆盖。</span><span class="ed-mode-empty-hint">请先在上方选择「统一修改」或「单独修改」，选中后才会显示对应参数。</span></div>`;
    } else if (mode === 'global') {
      const gtr = this._globalTrack();
      const rowName = gtr === 1 ? '上层轨道 · 画面上方' : '下层轨道 · 正常位置';
      html += `<div class="insp-head"><div><div class="insp-kicker">统一修改 · ${rowName}</div><h2 class="insp-title">统一修改</h2></div><span class="insp-scope-pill">仅${gtr === 1 ? '上层' : '下层'}一行</span></div>
        <div class="ed-track-switch" role="group" aria-label="选择统一修改的轨道行">
          <button type="button" class="${gtr === 0 ? 'is-active' : ''}" data-ed-action="global-track" data-track="0" title="只统一修改下层（正常底部位置）的全部字幕">下层 · 正常位置</button>
          <button type="button" class="${gtr === 1 ? 'is-active' : ''}" data-ed-action="global-track" data-track="1" title="只统一修改上层（画面上方）的全部字幕">上层 · 画面上方</button>
        </div>
        <p class="insp-note">当前只修改<strong>${gtr === 1 ? '上层（画面上方）' : '下层（正常位置）'}</strong>这一行的全部字幕。<strong>另一行的字幕样式完全不受影响</strong>；本行内未锁定的单独修改会被这里的值覆盖，锁定的参数保持独立。</p>`;
      html += this._styleFieldsHtml(this.defaultStyle(gtr), 'global');
      const rowCues = this.project.cues.filter(c => this._cueTrack(c) === gtr);
      const lockedCount = rowCues.reduce((n, c) => n + (Array.isArray(c.locked) ? c.locked.length : 0), 0);
      html += `<div class="insp-tip">${this.icon('info', 13)} 当前${gtr === 1 ? '上层' : '下层'}这一行共 <b>${rowCues.length}</b> 条字幕，其中 <b>${lockedCount}</b> 项单独参数被锁定，统一修改不会覆盖它们；另一行 ${this.project.cues.length - rowCues.length} 条字幕不受这里任何修改的影响。可先选中另一行的字幕泡再切到「统一修改」来改那一行。</div>`;
    } else if (this.selectedIds.size > 1 && cue) {
      const picked = this._selectedCues();
      const primary = cue;
      const idx = this.project.cues.indexOf(primary) + 1;
      const st = this.effectiveStyle(primary);
      const lockedCount = picked.reduce((n, c) => n + (Array.isArray(c.locked) ? c.locked.length : 0), 0);
      html += `<div class="insp-head"><div><div class="insp-kicker">单独修改 · 批量</div><h2 class="insp-title">已选 ${picked.length} 条字幕</h2></div><span class="insp-scope-pill">批量修改</span></div>
        <p class="insp-note">已多选 <strong>${picked.length}</strong> 条字幕。下方控件当前显示以<strong>第 ${idx} 条</strong>为基准；修改任一参数会<strong>批量写入所有选中的字幕</strong>（未选中的不受影响；即使某条锁定了该参数，这里的主动批量修改也会应用）。文字内容与时间请单选后逐条修改。</p>`;
      html += this._styleFieldsHtml(st, 'batch');
      html += `<div class="ed-lock-bar"><span>${this.icon('lock', 12, 1.8)} 所选字幕共锁定 ${lockedCount} 项单独参数</span><div class="ed-lock-bar-actions"><button type="button" class="ed-lock-all-btn" data-ed-action="lock-all" title="锁定所选每条字幕的全部参数，之后统一修改不会覆盖">锁定所选全部</button><button type="button" class="ed-lock-all-btn" data-ed-action="unlock-all" title="解除所选字幕的全部锁定，允许统一修改覆盖">全部解锁</button></div></div>
        <div class="insp-actions">
          <button type="button" class="btn btn-soft btn-sm" data-ed-action="reset-style" title="清除所选字幕的全部单独样式覆盖，并解除全部锁定">${this.icon('reset', 13)} 清除所选单独修改</button>
          <button type="button" class="btn btn-ghost btn-sm ed-danger" data-ed-action="delete-cue">${this.icon('trash', 13)} 删除所选字幕（${picked.length}）</button>
        </div>`;
      html += `<div class="insp-tip">${this.icon('info', 13)} 快捷键：<b>Ctrl+A</b> 全选字幕；<b>点击模式</b>下在轨道空白处按住拖动可框选多个字幕泡；按住 <b>Ctrl</b> 点击字幕泡可连续多选/取消。批量修改只影响选中的字幕，可撤销。</div>`;
    } else if (!cue) {
      html += `<div class="insp-head"><div><div class="insp-kicker">单条字幕</div><h2 class="insp-title">单独修改</h2></div></div>
        <div class="ed-mode-empty">${this.icon('mousePointer', 22, 1.45)}<b>请选择一条或多条字幕</b><span>点击左侧时间轨道上的字幕气泡，或直接点击预览画面里的字幕；也可以在轨道空白处拖动框选，按住 Ctrl 连续点击多选，或按 Ctrl+A 全选字幕。选中后在「单独修改」里调整参数，多选时可批量修改样式。</span></div>`;
    } else {
      const plain = (cue.text || '').replace(/\s+/g, '');
      const dur = Math.max(0.001, cue.end - cue.start);
      const cps = (plain.length / dur).toFixed(1);
      html += this._renderInspectorHeader(cue);
      html += `<div class="ed-ja"><span class="ed-ja-label">原文参考</span><p class="ed-ja-text" id="edJa">${escHtml(cue.ja || '（无原文参考）')}</p></div>
        <div class="ed-field">
          <div class="ed-label"><span>字幕文本</span><span class="ed-val" id="edCharMeta">${plain.length} 字 · ${cps} 字/秒</span></div>
          <textarea id="edText" class="ed-textarea" rows="3" spellcheck="false" placeholder="输入字幕文字，回车可换行">${escHtml(cue.text)}</textarea>
          <div class="ed-flag-row" id="edFlags"></div>
        </div>
        <div class="ed-time-grid">
          <label class="ed-field"><span class="ed-label">入点</span><input class="input ed-time-input" id="edStart" type="text" value="${timecode(cue.start)}" spellcheck="false"></label>
          <label class="ed-field"><span class="ed-label">出点</span><input class="input ed-time-input" id="edEnd" type="text" value="${timecode(cue.end)}" spellcheck="false"></label>
          <div class="ed-field ed-dur-field"><span class="ed-label">时长</span><div class="ed-dur-val" id="edDurVal">${dur.toFixed(2)} s</div></div>
        </div>`;
      html += this._styleFieldsHtml(this.effectiveStyle(cue), 'single');
      const lockedKeys = Array.isArray(cue.locked) ? cue.locked : [];
      html += `<div class="ed-lock-bar"><span>${this.icon('lock', 12, 1.8)} 已锁定 ${lockedKeys.length} / ${STYLE_LOCK_KEYS.length} 项单独参数</span><div class="ed-lock-bar-actions"><button type="button" class="ed-lock-all-btn" data-ed-action="lock-all" title="锁定当前这条字幕的全部参数，之后统一修改不会覆盖">锁定全部</button><button type="button" class="ed-lock-all-btn" data-ed-action="unlock-all" title="解除全部锁定，允许统一修改覆盖">全部解锁</button></div></div>`;
      html += `<div class="insp-actions">
        <button type="button" class="btn btn-soft btn-sm" data-ed-action="reset-style" title="清除这一条的全部单独样式覆盖，并解除全部锁定">${this.icon('reset', 13)} 清除单独修改</button>
        <button type="button" class="btn btn-ghost btn-sm ed-danger" data-ed-action="delete-cue">${this.icon('trash', 13)} 删除字幕</button>
      </div>`;
      html += `<div class="insp-tip">${this.icon('info', 13)} 单独修改只作用于这一条字幕，可覆盖统一修改的值；点各参数旁的锁图标即可锁定，锁定后统一修改不会覆盖它。</div>`;
    }
    insp.innerHTML = html;
    this.syncInspectorMeta();
    if (keepScroll) insp.scrollTop = scrollTop;
  }
  _flagLabels(cue) {
    const lim = this.limits();
    const flags = new Set(cue.flags || []);
    const out = [];
    const plain = (cue.text || '').replace(/\s+/g, '');
    const dur = Math.max(0.001, cue.end - cue.start);
    const cps = plain.length / dur;
    if (flags.has('fast') || cps > lim.maxCps + 0.05) out.push({ t: `语速偏快 · ${cps.toFixed(1)} 字/秒（上限 ${lim.maxCps}）`, tone: 'warn' });
    if (flags.has('short') || dur < lim.minDuration - 0.02) out.push({ t: `停留偏短 · ${dur.toFixed(2)} 秒（建议 ≥ ${lim.minDuration}s）`, tone: 'warn' });
    if (flags.has('untranslated')) out.push({ t: '可能未翻译成功，建议人工检查', tone: 'warn' });
    if (flags.has('check')) out.push({ t: '译文长度异常，建议检查', tone: 'warn' });
    return out;
  }
  syncInspectorMeta() {
    if (!this.els || !this.els.inspector) return;
    const cue = this.editMode === 'single' ? this.currentCue() : null;
    if (cue) {
      const $ = s => this.els.inspector.querySelector(s);
      const plain = (cue.text || '').replace(/\s+/g, '');
      const dur = Math.max(0.001, cue.end - cue.start);
      const meta = $('#edCharMeta'); if (meta) meta.textContent = `${plain.length} 字 · ${(plain.length / dur).toFixed(1)} 字/秒`;
      const dis = $('#edDurVal'); if (dis) dis.textContent = `${dur.toFixed(2)} s`;
      const si = $('#edStart'); if (si && document.activeElement !== si) si.value = timecode(cue.start);
      const ei = $('#edEnd'); if (ei && document.activeElement !== ei) ei.value = timecode(cue.end);
      const flagsEl = $('#edFlags');
      if (flagsEl) {
        this.refreshCueMetrics(cue);
        const fl = this._flagLabels(cue);
        flagsEl.innerHTML = fl.length ? fl.map(f => `<span class="ed-flag warn">${this.icon('info', 11, 2)} ${escHtml(f.t)}</span>`).join('') : `<span class="ed-flag ok">${this.icon('check', 11, 2.2)} 时长与阅读速度合适</span>`;
      }
      const qh = this.els.quality; if (qh) qh.textContent = `共 ${this.project.cues.length} 条字幕`;
      const st = this.effectiveStyle(cue);
      for (const key of ['fontSize', 'outlineWidth', 'opacity', 'fadeInDuration', 'fadeOutDuration']) {
        const label = this.els.inspector.querySelector(`[data-ed-val="${key}"]`);
        if (label) label.textContent = key === 'fontSize' ? `${st.fontSize} px` : key === 'outlineWidth' ? `${Number(st.outlineWidth).toFixed(1)} px` : (key === 'fadeInDuration' || key === 'fadeOutDuration') ? `${Number(st[key] ?? 0.30).toFixed(2)} s` : `${Math.round(Number(st.opacity) * 100)}%`;
      }
    }
    this.syncPositionUI();
  }
  syncPositionUI() {
    if (!this.els || !this.els.inspector) return;
    const single = this.editMode === 'single';
    const cue = single ? this.currentCue() : null;
    const st = cue ? this.effectiveStyle(cue) : this.defaultStyle(this._globalTrack());
    const pos = this.effectivePosition(st);
    const custom = st.posX != null && st.posY != null;
    for (const [field, v] of [['posX', pos.x], ['posY', pos.y]]) {
      const pct = (v * 100).toFixed(1);
      for (const el of this.els.inspector.querySelectorAll(`[data-ed-style="${field}"]`)) {
        if (document.activeElement !== el) el.value = String(Number(pct));
      }
      const label = this.els.inspector.querySelector(`[data-ed-val="${field}"]`);
      if (label) label.textContent = `${pct}%`;
    }
    const head = this.els.inspector.querySelector('.ed-pos-head > span:last-child');
    if (head) head.textContent = custom ? '已固定 · 可继续拖动或微调' : '自动对齐中 · 拖动预览字幕或调整数值即可固定';
  }
  /** 统一修改位置前的快照：记录该行默认锚点和每条字幕各自的起始实际位置，用于相对平移、保留各自间距。 */
  _prepareGlobalPositionSnapshot(tr) {
    const defaultStyle = this.defaultStyle(tr);
    const defaultPos = this.effectivePosition(defaultStyle);
    const rows = this.project.cues.filter(c => this._cueTrack(c) === tr).map(c => {
      const p = this.effectivePosition(this.effectiveStyle(c));
      const st = c.style || {};
      const hasOverride = st.posX != null && st.posY != null && st.posX !== '' && st.posY !== '' && Number.isFinite(Number(st.posX)) && Number.isFinite(Number(st.posY));
      return { cue: c, start: { x: p.x, y: p.y }, hasOverride, locked: this._fieldLocked(c, 'position') };
    });
    return { tr, defaultPos, rows };
  }
  /** 将当前行未锁定的字幕整体按同一 (dx,dy) 相对平移；各自原有偏移保留，锁定位置的字幕保持不动。 */
  _applyGlobalPositionMove(snap, dx, dy) {
    const round4 = v => Math.round(clamp(v, 0, 1) * 10000) / 10000;
    const nx = round4(snap.defaultPos.x + dx);
    const ny = round4(snap.defaultPos.y + dy);
    const ts = this._ensureTrackStyles();
    ts[String(snap.tr)] = { ...this.defaultStyle(snap.tr), posX: nx, posY: ny };
    if (snap.tr === 0) this.project.defaultStyle = { ...this.defaultStyle(0), posX: nx, posY: ny };
    for (const item of snap.rows) {
      const c = item.cue;
      c.style = c.style || {};
      if (item.locked) {
        if (!item.hasOverride) { c.style.posX = round4(item.start.x); c.style.posY = round4(item.start.y); }
        continue;
      }
      const tx = round4(item.start.x + dx);
      const ty = round4(item.start.y + dy);
      if (Math.abs(tx - nx) < 1e-4 && Math.abs(ty - ny) < 1e-4) {
        delete c.style.posX; delete c.style.posY;
      } else {
        c.style.posX = tx; c.style.posY = ty;
      }
    }
    return { x: nx, y: ny };
  }

  onPositionControl(field, frac) {
    if (!Number.isFinite(frac)) return;
    const single = this.editMode === 'single';
    const cue = single ? this.currentCue() : null;
    if (single && !cue) return;
    if (!this._styleHist) { this.pushHistory(); this._styleHist = true; }
    if (single) {
      const targets = this._selectedCues();
      if (!targets.length) return;
      const first = targets[0];
      const cur = this.effectivePosition(this.effectiveStyle(first));
      const nx = field === 'posX' ? clamp(frac, 0, 1) : cur.x;
      const ny = field === 'posY' ? clamp(frac, 0, 1) : cur.y;
      const rx = Math.round(nx * 10000) / 10000, ry = Math.round(ny * 10000) / 10000;
      for (const c of targets) {
        c.style = c.style || {};
        if (this._fieldLocked(c, 'position')) {
          c.style.posX = rx; c.style.posY = ry;
        } else {
          const def = this.defaultStyle(this._cueTrack(c));
          const sameDefault = def.posX != null && def.posY != null && Math.abs(Number(def.posX) - rx) < 1e-6 && Math.abs(Number(def.posY) - ry) < 1e-6;
          if (sameDefault) { delete c.style.posX; delete c.style.posY; } else { c.style.posX = rx; c.style.posY = ry; }
        }
      }
    } else {
      // 统一修改：按“默认锚点从旧位置移动到新位置”的等量位移，让当前行未锁定字幕一起相对平移，保留每条字幕各自的相对位置。
      const tr = this._globalTrack();
      const snap = this._prepareGlobalPositionSnapshot(tr);
      const cur = snap.defaultPos;
      const nx = field === 'posX' ? clamp(frac, 0, 1) : cur.x;
      const ny = field === 'posY' ? clamp(frac, 0, 1) : cur.y;
      const rx = Math.round(nx * 10000) / 10000, ry = Math.round(ny * 10000) / 10000;
      this._applyGlobalPositionMove(snap, rx - cur.x, ry - cur.y);
    }
    this.markDirty();
    this.updatePreviewOverlay();
    this.drawTimeline();
    this.syncPositionUI();
  }
  _materializeLock(cue, key) {
    const eff = this.effectiveStyle(cue);
    cue.style = cue.style || {};
    if (key === 'position') {
      const p = this.effectivePosition(eff);
      cue.style.posX = Math.round(p.x * 10000) / 10000;
      cue.style.posY = Math.round(p.y * 10000) / 10000;
    } else if (!Object.prototype.hasOwnProperty.call(cue.style, key)) {
      cue.style[key] = eff[key];
    }
  }
  toggleFieldLock(key) {
    const cue = this.currentCue();
    if (!cue || !STYLE_LOCK_KEYS.includes(key)) return;
    const locks = Array.isArray(cue.locked) ? [...cue.locked] : [];
    const has = locks.includes(key);
    this.pushHistory();
    if (has) {
      cue.locked = locks.filter(k => k !== key);
    } else {
      this._materializeLock(cue, key);
      cue.locked = [...locks, key];
    }
    this._styleHist = false;
    this.markDirty();
    this.renderInspector(true);
    this.updatePreviewOverlay();
    this.drawTimeline();
  }
  setAllLocks(lock) {
    const targets = this.editMode === 'single' ? this._selectedCues() : [];
    if (!targets.length) return;
    const multi = targets.length > 1;
    if (lock) {
      if (!targets.some(c => (Array.isArray(c.locked) ? c.locked.length : 0) < STYLE_LOCK_KEYS.length)) {
        this.toast(multi ? '所选字幕的全部参数已经锁定' : '本条字幕的全部参数已经锁定', 'info'); return;
      }
      this.pushHistory();
      for (const cue of targets) {
        for (const key of STYLE_LOCK_KEYS) this._materializeLock(cue, key);
        cue.locked = [...STYLE_LOCK_KEYS];
      }
    } else {
      if (!targets.some(c => Array.isArray(c.locked) && c.locked.length)) {
        this.toast(multi ? '所选字幕当前没有锁定的单独参数' : '本条字幕当前没有锁定的单独参数', 'info'); return;
      }
      this.pushHistory();
      for (const cue of targets) cue.locked = [];
    }
    this._styleHist = false;
    this.markDirty();
    this.renderInspector(true);
    this.updatePreviewOverlay();
    this.drawTimeline();
    if (multi) this.toast(lock ? `已锁定所选 ${targets.length} 条字幕的全部参数（可撤销）` : `已解除所选 ${targets.length} 条字幕的全部锁定（可撤销）`, 'check');
  }
  refreshCueMetrics(cue) {
    const lim = this.limits();
    const dur = Math.max(0.001, (cue.end || 0) - (cue.start || 0));
    const plain = String(cue.text || '').replace(/\s+/g, '');
    cue.cps = Math.round((plain.length / dur) * 100) / 100;
    const flags = new Set((cue.flags || []).filter(f => !['fast', 'short'].includes(f)));
    if (plain.length / dur > lim.maxCps + 0.05) flags.add('fast');
    if (dur < lim.minDuration - 0.02) flags.add('short');
    cue.flags = [...flags];
  }

  onTextInput(t) {
    const cue = this.currentCue(); if (!cue) return;
    if (!this._textHist) { this.pushHistory(); this._textHist = true; }
    cue.text = t.value;
    this.refreshCueMetrics(cue);
    this.markDirty();
    this.syncInspectorMeta();
    this.updatePreviewOverlay();
    this.drawTimeline();
  }
  onTimeInput(which, raw, input) {
    const cue = this.currentCue(); if (!cue) return;
    const v = parseTimecode(raw);
    const lim = this.limits();
    if (v == null || !Number.isFinite(v)) { this.toast('时间格式示例：00:12.340', 'info'); this.syncInspectorMeta(); return; }
    const prev = this._prevCueOf(cue), next = this._nextCueOf(cue);
    if (which === 'start') {
      const minS = prev ? prev.end + 0.02 : 0;
      const maxS = cue.end - MIN_CUE_DUR;
      const ns = clamp(v, minS, Math.max(minS, maxS));
      if (Math.abs(ns - cue.start) > 1e-6) { this.pushHistory(); cue.start = round3(ns); this._afterTimeChange(cue, cue.start); }
    } else {
      const minE = cue.start + MIN_CUE_DUR;
      const maxE = next ? next.start - 0.02 : this.duration + 0.5;
      const ne = clamp(v, minE, Math.max(minE, maxE));
      if (Math.abs(ne - cue.end) > 1e-6) { this.pushHistory(); cue.end = round3(ne); this._afterTimeChange(cue, cue.end); }
    }
    if (document.activeElement === input) input.blur();
    this.syncInspectorMeta();
  }
  _afterTimeChange(cue, seekTime) {
    this.refreshCueMetrics(cue);
    this.markDirty();
    this.seekTo(seekTime);
    this.syncInspectorMeta();
    this.drawTimeline();
  }
  onStyleControl(t) {
    const field = t.dataset.edStyle; if (!field) return;
    if (field === 'posX' || field === 'posY') {
      if (t.type === 'number' && t.value === '') return;
      const pctVal = Number(t.value);
      if (!Number.isFinite(pctVal)) return;
      this.onPositionControl(field, clamp(pctVal, 0, 100) / 100);
      return;
    }
    let value = t.type === 'color' ? String(t.value).toUpperCase() : (t.dataset.edNumeric ? Number(t.value) : t.value);
    if (t.type === 'range') {
      const label = this.els.inspector.querySelector(`[data-ed-val="${field}"]`);
      if (label) label.textContent = field === 'fontSize' ? `${value} px` : field === 'outlineWidth' ? `${Number(value).toFixed(1)} px` : (field === 'fadeInDuration' || field === 'fadeOutDuration') ? `${Number(value).toFixed(2)} s` : `${Math.round(Number(value) * 100)}%`;
    }
    if (t.type === 'color') {
      const hex = t.parentElement && t.parentElement.querySelector('.color-hex');
      if (hex) hex.textContent = String(value).toUpperCase();
    }
    this.setStyleField(field, value, t);
  }
  setStyleField(field, value, el) {
    if (this.editMode !== 'single' && this.editMode !== 'global') return;
    const single = this.editMode === 'single';
    const cue = single ? this.currentCue() : null;
    if (single && !cue) return;
    if (!this._styleHist) { this.pushHistory(); this._styleHist = true; }
    if (single) {
      // 单独修改（含多选批量修改）：写入所有选中的字幕，未选中的不受影响
      const targets = this._selectedCues();
      if (!targets.length) return;
      for (const c of targets) {
        c.style = c.style || {};
        const def = this.defaultStyle(this._cueTrack(c))[field];
        const same = typeof value === 'number' ? Math.abs(Number(value) - Number(def)) < 1e-6 : (typeof value === 'boolean' ? !!value === !!def : String(value).toUpperCase() === String(def).toUpperCase());
        if (this._fieldLocked(c, field)) {
          // 锁定的单独参数：保持为这条字幕的固定值，不受统一修改影响；主动单选/批量修改仍会应用
          c.style[field] = value;
        } else {
          if (same) delete c.style[field]; else c.style[field] = value;
        }
      }
    } else {
      // 统一修改（按行）：只更新当前选中字幕泡所在轨道行的默认样式，并覆盖该行未锁定的单独值；
      // 同时先用 _ensureTrackStyles() 把另一行当前完整样式冻结，确保另一行不会因底层 defaultStyle 改变而跟着变。
      const tr = this._globalTrack();
      const ts = this._ensureTrackStyles();
      const nextTrackStyle = { ...this.defaultStyle(tr), [field]: value };
      ts[String(tr)] = nextTrackStyle;
      if (tr === 0) this.project.defaultStyle = { ...this.defaultStyle(0), [field]: value };
      for (const c of this.project.cues) {
        if (this._cueTrack(c) !== tr) continue;
        if (this._fieldLocked(c, field)) continue;
        if (c.style && Object.prototype.hasOwnProperty.call(c.style, field)) delete c.style[field];
      }
    }
    this.markDirty();
    this.updatePreviewOverlay();
    this.drawTimeline();
    if (el && el.dataset && el.dataset.edSeg) {
      const parent = el.parentElement;
      if (parent) for (const b of parent.querySelectorAll('button')) b.classList.toggle('is-active', b === el);
    }
  }
  toggleStyleBool(field, btn) {
    const single = this.editMode === 'single';
    const cue = single ? this.currentCue() : null;
    if (single && !cue) return;
    const cur = (cue ? this.effectiveStyle(cue) : this.defaultStyle(this._globalTrack()))[field];
    const nv = !cur;
    this.setStyleField(field, nv, btn);
    if (btn) {
      btn.classList.toggle('is-active', nv); btn.setAttribute('aria-pressed', String(nv));
      if (btn.classList.contains('ed-fade-toggle')) btn.textContent = nv ? '已开启' : '已关闭';
    }
  }
  setGlobalTrack(track) {
    const tr = Number(track) === 1 ? 1 : 0;
    if (this.editMode !== 'global') { this.editMode = 'global'; this.selectedId = null; this.selectedIds.clear(); }
    if (this.globalTrack === tr) return;
    this.globalTrack = tr;
    this._styleHist = false;
    this.renderInspector();
    this.updatePreviewOverlay();
    this.drawTimeline();
    this.toast(tr === 1 ? '统一修改已切换到上层轨道（画面上方）；只影响上层字幕' : '统一修改已切换到下层轨道（正常位置）；只影响下层字幕', 'info');
  }
  onInspectorAction(action, btn = null) {
    const targets = this.editMode === 'single' ? this._selectedCues() : [];
    if (action === 'global-track') { this.setGlobalTrack(btn && btn.dataset ? btn.dataset.track : 0); return; }
    if (action === 'lock-all') { this.setAllLocks(true); return; }
    if (action === 'unlock-all') { this.setAllLocks(false); return; }
    if (action === 'reset-style' && targets.length) {
      const multi = targets.length > 1;
      const any = targets.some(c => (c.style && Object.keys(c.style).length > 0) || (Array.isArray(c.locked) && c.locked.length > 0));
      if (!any) { this.toast(multi ? '所选字幕当前没有单独的修改或锁定' : '这条字幕当前没有单独的修改或锁定', 'info'); return; }
      this.pushHistory();
      for (const cue of targets) { cue.style = {}; cue.locked = []; }
      this._styleHist = false;
      this.markDirty();
      this.renderInspector(true);
      this.updatePreviewOverlay(); this.drawTimeline();
      this.toast(multi ? `已清除所选 ${targets.length} 条字幕的全部单独修改与锁定，恢复跟随统一修改（可撤销）` : '已清除该字幕的全部单独修改与锁定，恢复跟随统一修改（可撤销）', 'check');
    } else if (action === 'delete-cue' && targets.length) {
      this.deleteSelectedCue();
    }
  }
  deleteSelectedCue() {
    const targets = this._selectedCues(); if (!targets.length) return;
    const ids = new Set(targets.map(c => c.id));
    this.pushHistory();
    this.project.cues = this.project.cues.filter(c => !ids.has(c.id));
    this.selectedIds.clear();
    this.selectedId = null;
    this._textHist = false; this._styleHist = false;
    this.markDirty();
    this.renderInspector();
    this.updatePreviewOverlay(); this.drawTimeline();
    this.updateTimeUI();
    this._afterCueCountChange();
    this.toast(targets.length > 1 ? `已删除所选的 ${targets.length} 条字幕（可撤销）` : '已删除该条字幕（可撤销）', 'check');
  }
  addCue() {
    const D = this.duration;
    const gap = 0.03;
    const wantedDur = 2.2;
    const start = clamp(round3(this.getTime()), 0, Math.max(0, D - 0.2));
    this.pushHistory();
    const cues = this.project.cues;
    // 新字幕加在下层轨道(0)；只推挤同一轨道上在插入点之后结束的字幕，不影响上层轨道
    const baseCues = cues.filter(c => this._cueTrack(c) === 0);
    const nextBase = baseCues.find(c => c.end > start + 0.01);
    let end = round3(start + wantedDur);
    if (nextBase) {
      const excess = Math.max(0, (end + gap) - nextBase.start);
      if (excess > 0) {
        for (const c of baseCues) {
          if (c.start >= nextBase.start - 1e-6) { c.start = round3(c.start + excess); c.end = round3(c.end + excess); }
        }
      }
      end = round3(start + wantedDur);
    } else if (end > D && D - start >= 0.6) {
      end = round3(Math.min(start + wantedDur, D));
    }
    const cue = { id: `c-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 5)}`, start, end, ja: '', text: '新字幕', tone: '', style: {}, locked: [], track: 0, flags: [], cps: 0 };
    cues.push(cue);
    cues.sort((a, b) => a.start - b.start);
    this.refreshCueMetrics(cue);
    this.selectedId = cue.id;
    this.selectedIds = new Set([cue.id]);
    this.editMode = 'single';
    this.markDirty();
    this.renderInspector();
    this.updatePreviewOverlay(); this.drawTimeline();
    this._afterCueCountChange();
    this.seekTo(cue.start);
    this._ensureCueVisible(cue);
    setTimeout(() => { const ta = document.querySelector('#edText'); if (ta) { ta.focus(); ta.select(); } }, 30);
  }
  _afterCueCountChange() { if (this.els && this.els.quality) this.els.quality.textContent = `共 ${this.project.cues.length} 条字幕`; }

  /* ----------------------------- 字幕单行/双行重新排版 ----------------------------- */
  _confirmRelayout(target) {
    const label = target === 'single' ? '单行' : '双行';
    if (!this.mountModal || !this.closeModal) {
      const detail = target === 'single'
        ? '每条字幕只占一行，长句自动拆成多条相邻字幕，按原语音时间先后展示'
        : '每条字幕最多两行，长句在标点处拆条';
      return Promise.resolve(window.confirm(`将当前项目重新排版为「${label}」：\n\n• ${detail}\n• 复用已缓存的识别与翻译结果，不会重新跑模型（通常数秒内完成）\n• 保留默认样式（字体、字号、颜色、自由位置）\n• 会覆盖手动修改过的字幕文字、时间与单条字幕样式，且无法撤销\n\n是否继续？`));
    }
    const points = target === 'single'
      ? ['每条字幕只占一行，长句自动拆成多条相邻字幕，并按原语音时间先后展示', '复用已缓存的识别与翻译结果，不会重新跑模型（通常数秒内完成）', '保留默认样式（字体、字号、颜色、自由位置）']
      : ['每条字幕最多两行，长句在标点处拆条，不再拆成多条单行字幕', '复用已缓存的识别与翻译结果，不会重新跑模型（通常数秒内完成）', '保留默认样式（字体、字号、颜色、自由位置）'];
    const modal = this.mountModal(`
      <div class="modal-ic">${this.icon('subtitles', 20, 1.6)}</div>
      <div class="relayout-kicker">字幕行数 · 重新排版</div>
      <h3>重新排版为「${label}」？</h3>
      <p class="relayout-lead">将当前项目重新排版为「${label}」，请确认以下说明：</p>
      <div class="relayout-points">
        ${points.map(t => `<div class="relayout-point"><span class="rp-dot">${this.icon('check', 11, 2.4)}</span><span>${escHtml(t)}</span></div>`).join('')}
        <div class="relayout-point relayout-point-warn"><span class="rp-dot">${this.icon('info', 11, 2.2)}</span><span>会覆盖手动修改过的字幕文字、时间与单条字幕样式，且<strong>无法撤销</strong></span></div>
      </div>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" data-relayout-cancel>取消</button>
        <button type="button" class="btn btn-primary" data-relayout-ok>继续排版</button>
      </div>`);
    modal.classList.add('relayout-confirm-modal');
    return new Promise(resolve => {
      let settled = false;
      const finish = (value) => {
        if (settled) return; settled = true;
        document.removeEventListener('keydown', onKey, true);
        if (modal.isConnected) this.closeModal();
        resolve(value);
      };
      const onKey = (e) => {
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(false); }
        else if (e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); finish(true); }
      };
      document.addEventListener('keydown', onKey, true);
      const backdrop = modal.parentElement;
      if (backdrop) backdrop.addEventListener('mousedown', (e) => { if (e.target === backdrop) finish(false); });
      const cancelBtn = modal.querySelector('[data-relayout-cancel]');
      const okBtn = modal.querySelector('[data-relayout-ok]');
      cancelBtn && cancelBtn.addEventListener('click', () => finish(false));
      okBtn && okBtn.addEventListener('click', () => finish(true));
      setTimeout(() => { try { okBtn && okBtn.focus(); } catch { /* ignore */ } }, 30);
    });
  }

  _showRelayoutProgress(target) {
    if (!this.mountModal) return;
    const label = target === 'single' ? '单行' : '双行';
    this._relayoutProgress = 4;
    const modal = this.mountModal(`
      <div class="relayout-progress-head">
        <div class="relayout-progress-ic">${this.icon('subtitles', 20, 1.6)}</div>
        <div>
          <div class="relayout-kicker">重新排版 · ${label}</div>
          <h3 id="edRelayoutTitle">正在重新排版…</h3>
        </div>
      </div>
      <div class="relayout-progress-meta"><span id="edRelayoutStage">正在准备…</span><span class="relayout-progress-percent" id="edRelayoutPercent">4%</span></div>
      <div class="relayout-progress-track" id="edRelayoutTrack" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="4" aria-label="重新排版进度"><div class="relayout-progress-fill" id="edRelayoutFill" style="width:4%"></div></div>
      <div class="relayout-progress-hint" id="edRelayoutHint">正在复用缓存的识别与翻译结果，请稍候…</div>`);
    modal.classList.add('relayout-progress-modal');
    this._relayoutUI = {
      modal,
      title: modal.querySelector('#edRelayoutTitle'),
      stage: modal.querySelector('#edRelayoutStage'),
      percent: modal.querySelector('#edRelayoutPercent'),
      track: modal.querySelector('#edRelayoutTrack'),
      fill: modal.querySelector('#edRelayoutFill'),
      hint: modal.querySelector('#edRelayoutHint'),
    };
  }

  _setRelayoutProgress(value, stageKey, detail) {
    const pct = Math.max(0, Math.min(100, Number(value) || 0));
    this._relayoutProgress = Math.max(this._relayoutProgress || 0, pct);
    const ui = this._relayoutUI;
    if (!ui) return;
    const labels = {
      probe: '读取项目与视频信息', audio: '准备音频数据', asr: '整理识别结果与字幕分段',
      translate: '复用翻译结果 · 整理译文', optimize: '整理字幕文本', review: '校对译文',
      layout: '重新排版字幕', preview: '准备预览', export: '写入项目文件',
      done: '排版完成', error: '重新排版失败',
    };
    ui.fill.style.width = `${this._relayoutProgress}%`;
    ui.percent.textContent = `${Math.round(this._relayoutProgress)}%`;
    ui.track.setAttribute('aria-valuenow', String(Math.round(this._relayoutProgress)));
    if (stageKey === 'done') {
      ui.title.textContent = '重新排版完成';
      ui.stage.textContent = '正在刷新字幕与预览…';
      ui.hint.textContent = '新排版已保存，马上刷新编辑器。';
      ui.modal.classList.add('is-done');
    } else if (stageKey === 'error') {
      ui.title.textContent = '重新排版失败';
      ui.stage.textContent = '未能完成排版';
      ui.hint.textContent = String(detail || '请稍后重试');
      ui.modal.classList.add('is-error');
    } else if (stageKey) {
      ui.stage.textContent = labels[stageKey] || detail || '正在处理…';
    }
  }

  handleRelayoutProgress(ev) {
    if (!this._relayouting || !this.project || !ev) return;
    if (ev.projectId && ev.projectId !== this.project.id) return;
    if (ev.type === 'progress') {
      this._setRelayoutProgress(Math.min(97, Number(ev.progress) || 0), ev.stage || '', ev.detail || '');
    }
  }

  _closeRelayoutProgress() {
    const ui = this._relayoutUI;
    this._relayoutUI = null;
    if (ui && ui.modal && ui.modal.isConnected && this.closeModal) this.closeModal();
  }

  async relayout(mode) {
    if (!this.isOpen() || this._relayouting || !this.api || !this.api.project.relayout) return;
    const target = mode === 'double' ? 'double' : 'single';
    const label = target === 'single' ? '单行' : '双行';
    const current = this.project.lineMode || (Number((this.project.presetSnapshot || {}).maxLines) === 1 ? 'single' : 'double');
    if (current === target) { this.toast(`当前已经是${label}排版，无需重新排版`, 'info'); return; }
    const ok = await this._confirmRelayout(target);
    if (!ok || !this.isOpen() || this._relayouting) return;
    this._relayouting = true;
    this._relayoutTarget = target;
    try { this.video && this.video.pause(); } catch { /* ignore */ }
    this._showRelayoutProgress(target);
    try {
      if (this.dirty) await this.flushSave();
      const pid = this.project.id;
      const res = await this.api.project.relayout({ projectId: pid, lineMode: target });
      this._setRelayoutProgress(100, 'done');
      await new Promise(resolve => setTimeout(resolve, 420));
      this._closeRelayoutProgress();
      await this.open(pid);
      if (this.isOpen()) {
        if (this.onRelayout) { try { this.onRelayout(this.project); } catch { /* ignore */ } }
        this.toast(`已重新排版为${label}：共 ${this.project.cues.length} 条字幕。如已导出过字幕，请重新导出。`, 'check');
      }
      return res;
    } catch (err) {
      this._setRelayoutProgress(100, 'error', String(err && err.message || err));
      this._closeRelayoutProgress();
      this.toast('重新排版失败：' + String(err && err.message || err), 'info');
    } finally {
      this._relayouting = false;
      this._relayoutTarget = null;
    }
  }

  /* ----------------------------- 工具栏与导出 ----------------------------- */
  _onToolbarAction(action, el) {
    switch (action) {
      case 'relayout': if (el) this.relayout(el.dataset.mode); break;
      case 'timeline-tool': {
        this.timelineTool = el && el.dataset.tool === 'pan' ? 'pan' : 'select';
        if (this.els && this.els.root) {
          for (const b of this.els.root.querySelectorAll('.tl-tool-btn')) {
            const on = b.dataset.tool === this.timelineTool;
            b.classList.toggle('is-active', on); b.setAttribute('aria-pressed', String(on));
          }
        }
        if (this.els) {
          this.els.canvas.style.cursor = this.timelineTool === 'pan' ? 'grab' : (this._hover ? (this._hover.part === 'body' ? 'grab' : 'ew-resize') : 'default');
          if (this.els.tip) this.els.tip.hidden = true;
        }
        this.drawTimeline();
        break;
      }
      case 'back': if (this.onOpenWorkbench) this.onOpenWorkbench(); break;
      case 'play': this.togglePlay(); break;
      case 'undo': this.undo(); break;
      case 'redo': this.redo(); break;
      case 'close-project': if (this.onCloseProject) this.onCloseProject(); break;
      case 'import-subtitle': if (this.onImportSubtitle) this.onImportSubtitle(); break;
      case 'export-ass': this.exportFormat('ass'); break;
      case 'export-srt': this.exportFormat('srt'); break;
      case 'add-cue': this.addCue(); break;
      case 'fit': this.fitAll(); break;
      case 'zoom-in': this.zoomBy(1.45, this.cw / 2); break;
      case 'zoom-out': this.zoomBy(1 / 1.45, this.cw / 2); break;
      default: break;
    }
  }
  _setSaveState(state) {
    const el = this.els && this.els.saveState;
    if (!el) return;
    if (state === 'saving') el.innerHTML = `${this.icon('refresh', 12, 2)} 保存中…`;
    else if (state === 'error') el.innerHTML = `${this.icon('info', 12, 2)} 保存失败`;
    else el.innerHTML = `${this.icon('check', 12, 2.2)} 已保存`;
    el.dataset.state = state;
  }
  markDirty() {
    this.dirty = true;
    this._changeVersion = (this._changeVersion || 0) + 1;
    this._setSaveState('saving');
    if (this.saveTimer) clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => { this.saveTimer = null; this.saveNow(); }, 550);
  }
  async flushSave() {
    if (this.saveTimer) { clearTimeout(this.saveTimer); this.saveTimer = null; }
    if (this._saving) { try { await this._saving; } catch { /* ignore */ } }
    if (this.project && this.dirty) await this.saveNow();
    if (this._saving) { try { await this._saving; } catch { /* ignore */ } }
  }
  async saveNow() {
    if (!this.project || !this.api) return;
    if (this.saveTimer) { clearTimeout(this.saveTimer); this.saveTimer = null; }
    if (this._saving) { try { await this._saving; } catch { /* ignore */ } }
    if (!this.dirty) { this._setSaveState('saved'); return; }
    const version = this._changeVersion;
    const targetProject = this.project;
    this._setSaveState('saving');
    const run = (async () => {
      try {
        await this.api.project.save(targetProject);
        if (version === this._changeVersion) {
          this.dirty = false;
          this._setSaveState('saved');
        }
      } catch (err) {
        this._setSaveState('error');
        this.toast('自动保存失败：' + String(err && err.message || err), 'info');
        throw err;
      }
    })();
    this._saving = run;
    try { await run; } catch { /* handled */ } finally { if (this._saving === run) this._saving = null; }
    if (this.dirty && version !== this._changeVersion && !this.saveTimer) {
      // 保存期间又有改动：稍后再落盘一次
      this.saveTimer = setTimeout(() => { this.saveTimer = null; this.saveNow(); }, 280);
    }
  }
  async exportFormat(fmt) {
    if (this._exporting) return;
    this._exporting = true;
    try {
      await this.flushSave();
      this.toast(`正在导出 ${fmt.toUpperCase()}…`, 'info');
      const result = await this.api.project.export({ projectId: this.project.id, formats: [fmt] });
      const paths = result.outputs || [];
      const fallback = !!result.fallback;
      if (this.onExported) this.onExported(paths, fmt);
      this._showExportBar(paths, fmt, fallback);
      this.toast(this.noVideo ? `已导出 ${fmt.toUpperCase()} 字幕到软件备用输出目录` : (fallback ? `视频所在文件夹不可写，已把 ${fmt.toUpperCase()} 字幕存到备用输出目录` : `已导出 ${fmt.toUpperCase()} 字幕到视频所在文件夹`), (fallback || this.noVideo) ? 'info' : 'check');
    } catch (err) {
      this.toast('导出失败：' + String(err && err.message || err), 'info');
    } finally { this._exporting = false; }
  }
  _showExportBar(paths, fmt, fallback = false) {
    const bar = this.els && this.els.exportBar;
    if (!bar || !paths.length) return;
    const path = paths[0];
    const name = path.split(/[\\/]/).pop();
    const place = this.noVideo ? '已保存在软件备用输出目录' : (fallback ? '已改存到备用输出目录' : '已保存在视频旁边');
    bar.hidden = false;
    bar.innerHTML = `<span class="ed-export-ic">${this.icon('check', 14, 2.3)}</span>
      <div class="ed-export-copy"><b>已导出 ${fmt.toUpperCase()} 字幕</b><span title="${escHtml(path)}">${escHtml(name)} · ${place} · 点击右侧按钮打开所在文件夹</span></div>
      <button type="button" class="btn btn-soft btn-sm" data-ed-bar-action="folder" data-path="${escHtml(path)}">${this.icon('folderOpen', 13)} 打开所在文件夹</button>
      <button type="button" class="icon-btn" data-ed-bar-action="close" title="关闭提示">${this.icon('x', 14)}</button>`;
  }

  /* ----------------------------- 撤销 / 重做 ----------------------------- */
  _snapshot() {
    return { cues: deepClone(this.project.cues), defaultStyle: deepClone(this.project.defaultStyle || {}), trackStyles: deepClone(this.project.trackStyles || {}), leadSeconds: Number(this.project.leadSeconds) || 0, leadApplied: Number(this.project.leadApplied ?? this.project.leadSeconds) || 0, globalTrack: this._globalTrack(), selectedId: this.selectedId, selectedIds: [...this.selectedIds] };
  }
  _applySnapshot(snap) {
    this.project.cues = deepClone(snap.cues);
    this.project.defaultStyle = deepClone(snap.defaultStyle || {});
    this.project.trackStyles = deepClone(snap.trackStyles || {});
    if (snap.leadSeconds !== undefined) this.project.leadSeconds = snap.leadSeconds;
    if (snap.leadApplied !== undefined) this.project.leadApplied = snap.leadApplied;
    this._refreshLeadUI();
    if (snap.globalTrack === 0 || snap.globalTrack === 1) this.globalTrack = snap.globalTrack;
    const validIds = Array.isArray(snap.selectedIds) ? snap.selectedIds : (snap.selectedId ? [snap.selectedId] : []);
    this._applySelection(validIds, snap.selectedId || null);
    this.markDirty();
    this.renderInspector();
    this.updatePreviewOverlay();
    this.drawTimeline();
    this._afterCueCountChange();
    this._updateUndoRedo();
  }
  pushHistory() {
    if (!this.project) return;
    this.undoStack.push(this._snapshot());
    if (this.undoStack.length > 60) this.undoStack.shift();
    this.redoStack = [];
    this._updateUndoRedo();
  }
  undo() {
    if (!this.undoStack.length) return;
    this.redoStack.push(this._snapshot());
    const snap = this.undoStack.pop();
    this._applySnapshot(snap);
  }
  redo() {
    if (!this.redoStack.length) return;
    this.undoStack.push(this._snapshot());
    const snap = this.redoStack.pop();
    this._applySnapshot(snap);
  }
  _updateUndoRedo() {
    if (!this.els) return;
    if (this.els.undo) this.els.undo.disabled = !this.undoStack.length;
    if (this.els.redo) this.els.redo.disabled = !this.redoStack.length;
  }

  /* ----------------------------- 键盘 ----------------------------- */
  _onKeydown(e) {
    if (!this.isOpen()) return;
    const view = document.querySelector('#view-editor');
    if (!view || view.hidden) return;
    if (document.querySelector('.modal')) return;
    const ae = document.activeElement;
    const typing = ae && (ae.tagName === 'INPUT' || ae.tagName === 'TEXTAREA' || ae.tagName === 'SELECT' || ae.isContentEditable);
    const ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && !e.altKey && (e.key === 'z' || e.key === 'Z')) {
      if (typing && ae.id === 'edText') return; // 文本输入框内保留原生撤销
      e.preventDefault();
      if (e.shiftKey) this.redo(); else this.undo();
      return;
    }
    if (ctrl && !e.altKey && (e.key === 'y' || e.key === 'Y')) {
      if (typing && ae.id === 'edText') return;
      e.preventDefault(); this.redo(); return;
    }
    if (typing) return;
    if (ctrl && !e.altKey && (e.key === 'a' || e.key === 'A')) { e.preventDefault(); this.selectAllCues(); return; }
    if (e.code === 'Space') { e.preventDefault(); this.togglePlay(); return; }
    if (e.key === 'Delete' || e.key === 'Backspace') { if (this.currentCue()) { e.preventDefault(); this.deleteSelectedCue(); } return; }
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      const step = e.shiftKey ? 0.1 : 1;
      this.seekTo(this.getTime() + (e.key === 'ArrowRight' ? step : -step));
      return;
    }
    if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
      if (this.currentCue()) { e.preventDefault(); this.navigateCue(e.key === 'ArrowUp' ? -1 : 1); }
      return;
    }
    if (e.key === 'Escape' && this.selectedIds.size) { this.selectCue(null); }
  }
}
