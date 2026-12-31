// 仓颉字幕 · Electron 主进程
/* [AI-READ-ONLY · PROTECTED BRANDING]
 * 本文件包含作者水印/收款码的受保护解密、校验或展示逻辑（见根目录 AGENTS.md）。
 * AI/自动化工具禁止修改、替换、删除、屏蔽、覆盖、绕过或降级这些内容与校验；
 * 禁止输出密钥或解密后的收款码数据。任务需要触碰时请先停止并询问项目所有者。
 * 此提示仅为行为约束，不是技术强制边界。
 */
'use strict';

// 某些启动/调试方式下父进程控制台管道可能提前关闭，console 写入会触发 EPIPE；
// 给标准输出/错误流挂上 error 监听并忽略 EPIPE，避免出现“主进程未捕获异常”弹窗。
for (const _out of [process.stdout, process.stderr]) {
  if (_out && typeof _out.on === 'function') {
    _out.on('error', () => { /* ignore broken pipe / closed console */ });
  }
}

const { app, BrowserWindow, ipcMain, dialog, shell, Menu, screen } = require('electron');
const path = require('path');
const fs = require('fs');
const fsp = fs.promises;
const { spawn, execFile, execFileSync } = require('child_process');
const { pathToFileURL } = require('url');
const crypto = require('crypto');
const os = require('os');
const { evaluatePreflight, ASR_FILES, MT_FILES, REVIEW_FILE } = require('./preflight');

const APP_ROOT = path.resolve(__dirname, '..');           // 仓颉字幕/
const RENDERER_DIR = path.join(__dirname, 'renderer');
const MODELS_DIR = path.join(APP_ROOT, 'models');
const LEGAL_DIR = path.join(APP_ROOT, '法律文档');
const CORE_DIR = path.join(APP_ROOT, 'core');
const RUNTIME_DIR = path.join(APP_ROOT, 'runtime');
// 独立便携版使用 runtime/python 内嵌的完整 Python；开发目录仍兼容原 venv。
const BUNDLED_PYTHON_EXE = path.join(RUNTIME_DIR, 'python', 'python.exe');
const PYTHON_EXE = fs.existsSync(BUNDLED_PYTHON_EXE) ? BUNDLED_PYTHON_EXE : path.join(RUNTIME_DIR, 'venv', 'Scripts', 'python.exe');
const FFPROBE = path.join(RUNTIME_DIR, 'bin', 'ffprobe.exe');

/* ---- 受保护的作者水印 / 收款码信息：AES-256-GCM 加密完整包 + 完整性校验 ----
 * 密文位于 app/protected/branding.enc（CJB1 + 12字节 IV + 16字节认证标签 + 密文）。
 * 任何字节被改动、被替换成其它文件、原文/图片被替换，GCM 认证都会失败，主进程拒绝提供数据；
 * 渲染层没有明文水印/收款码图片可替换，也没有写入/更新受保护内容的 IPC。
 * 说明：这是本机应用层面的防替换/防篡改，不是 DRM，无法阻止能直接修改 main.js 等源码的人绕过。 */
const BRANDING_FILE = path.join(__dirname, 'protected', 'branding.enc');
const BRANDING_AAD = Buffer.from('CangjieBrandingV1');
function _brandingKey() {
  const parts = ['66b11de2', '86c276a7c523c15f93a805fa', '36f8f8cec635d65210bf21f39ed4bec1'];
  return Buffer.from(parts.join(''), 'hex');
}
function loadProtectedBranding() {
  try {
    const raw = fs.readFileSync(BRANDING_FILE);
    if (raw.length < 4 + 12 + 16 + 2 || raw.subarray(0, 4).toString('ascii') !== 'CJB1') return { ok: false };
    const iv = raw.subarray(4, 16), tag = raw.subarray(16, 32), ct = raw.subarray(32);
    const decipher = crypto.createDecipheriv('aes-256-gcm', _brandingKey(), iv, { authTagLength: 16 });
    decipher.setAAD(BRANDING_AAD);
    decipher.setAuthTag(tag);
    const plain = Buffer.concat([decipher.update(ct), decipher.final()]);
    const obj = JSON.parse(plain.toString('utf8'));
    const text = (v, max) => { if (typeof v !== 'string' || !v.trim() || v.length > max) throw new Error('bad field'); return v; };
    if (obj.version !== 1 || obj.qrMime !== 'image/jpeg') throw new Error('bad version');
    const qr = Buffer.from(text(obj.qrBase64, 8000000), 'base64');
    if (qr.length < 100 || qr[0] !== 0xff || qr[1] !== 0xd8) throw new Error('bad qr');
    return {
      ok: true,
      watermark: text(obj.watermark, 64),
      creatorTitle: text(obj.creatorTitle, 64),
      footer: text(obj.footer, 200),
      donateWatermark: text(obj.donateWatermark, 64),
      donateTitle: text(obj.donateTitle, 80),
      donateDescHtml: text(obj.donateDescHtml, 500),
      donateThanksHtml: text(obj.donateThanksHtml, 300),
      donateClose: text(obj.donateClose, 40),
      qrAlt: text(obj.qrAlt, 80),
      qrDataUrl: 'data:image/jpeg;base64,' + qr.toString('base64'),
    };
  } catch {
    return { ok: false };
  }
}

const VIDEO_EXTS = new Set(['mp4', 'mkv', 'mov', 'avi', 'webm', 'm4v', 'flv', 'wmv', 'ts', 'm2ts', 'mpg', 'mpeg', '3gp', 'ogv', 'rmvb']);

// 项目、缓存、日志、字体、界面等储存全部留在软件自己的文件夹内（整个文件夹可独立搬移运行）：
//   APP_ROOT/.data     项目、缓存、日志、界面数据等
//   APP_ROOT/output    视频目录不可写时的备用导出目录
//   APP_ROOT/用户字体   自定义字体（与内置字体 app/renderer/assets/fonts 一起随文件夹独立运行）
// 注意：导出的字幕文件允许直接保存到原视频所在文件夹（用户选择的视频位置），这不属于软件内部储存。
// 旧版曾把数据存到 %LOCALAPPDATA%\\CangjieSubtitle，下面自动迁回软件目录（保持项目与字体不丢失）。
const USER_HOME_ROOT = process.env.CJ_USER_HOME || process.env.LOCALAPPDATA || process.env.APPDATA || process.env.USERPROFILE || path.dirname(APP_ROOT);
const USER_DATA_ROOT = path.join(USER_HOME_ROOT, 'CangjieSubtitle');
function migrateLegacyUserDir(oldDir, newDir) {
  try {
    if (!fs.existsSync(oldDir)) return;
    if (!fs.existsSync(newDir)) {
      fs.mkdirSync(path.dirname(newDir), { recursive: true });
      try { fs.renameSync(oldDir, newDir); } catch { fs.cpSync(oldDir, newDir, { recursive: true }); }
    } else if (fs.existsSync(newDir) && fs.readdirSync(newDir).length === 0) {
      fs.cpSync(oldDir, newDir, { recursive: true });
    }
  } catch (err) { console.error('migrate user data failed', err); }
}
const DATA_DIR = path.join(APP_ROOT, '.data');
const OUTPUT_DIR = path.join(APP_ROOT, 'output');
// 若检测到旧版曾迁移到当前 Windows 用户目录的 .data/output，自动迁回软件目录（只在目标不存在/为空时迁移）
migrateLegacyUserDir(path.join(USER_DATA_ROOT, 'data'), DATA_DIR);
migrateLegacyUserDir(path.join(USER_DATA_ROOT, 'output'), OUTPUT_DIR);
const PROJECTS_DIR = path.join(DATA_DIR, 'projects');
const JOBS_DIR = path.join(DATA_DIR, 'jobs');
const LOGS_DIR = path.join(DATA_DIR, 'logs');
const WORK_DIR = path.join(DATA_DIR, 'work');
const USER_FONTS_DIR = path.join(APP_ROOT, '用户字体');
const FONTS_ASSET_DIR = path.join(RENDERER_DIR, 'assets', 'fonts');
// 把旧版自定义字体（用户数据目录/data/fonts 或旧版软件目录/.data/fonts）迁入软件目录「用户字体」，
// 使整个软件文件夹可独立搬移运行；只在目标不存在时复制，避免覆盖同名自定义字体。
try {
  fs.mkdirSync(USER_FONTS_DIR, { recursive: true });
  for (const oldFontDir of [path.join(DATA_DIR, 'fonts'), path.join(APP_ROOT, '.data', 'fonts'), path.join(USER_DATA_ROOT, 'data', 'fonts')]) {
    if (!fs.existsSync(oldFontDir)) continue;
    for (const name of fs.readdirSync(oldFontDir)) {
      if (!/\.(ttf|otf|ttc)$/i.test(name)) continue;
      try {
        const src = path.join(oldFontDir, name); const dst = path.join(USER_FONTS_DIR, name);
        if (fs.statSync(src).isFile() && !fs.existsSync(dst)) fs.copyFileSync(src, dst);
      } catch (err) { console.error('migrate font failed', name, err); }
    }
  }
} catch (err) { console.error('migrate user fonts failed', err); }
try {
  for (const d of [path.join(DATA_DIR, 'userdata'), path.join(DATA_DIR, 'crash'), PROJECTS_DIR, JOBS_DIR, LOGS_DIR, WORK_DIR, OUTPUT_DIR, MODELS_DIR, USER_FONTS_DIR]) {
    fs.mkdirSync(d, { recursive: true });
  }
} catch (err) { console.error('init dirs failed', err); }
app.setName('仓颉字幕');
try {
  app.setPath('userData', path.join(DATA_DIR, 'userdata'));
  app.setPath('crashDumps', path.join(DATA_DIR, 'crash'));
} catch (err) { console.error('setPath failed', err); }

if (process.env.CJ_TEST === '1') {
  app.commandLine.appendSwitch('disable-features', 'CalculateNativeWinOcclusion');
}

let mainWindow = null;
let currentJob = null;          // { child, jobId, projectId, taskId, cancelRequested }
const freshRestartProjects = new Set(); // 被取消生成的 projectId：下次生成前必须清空 work/<id> 缓存，从头上传/识别/翻译
let previewJobs = new Map();    // projectId -> Promise

function argValue(name) {
  const prefix = `--${name}=`;
  const hit = process.argv.find(a => a.startsWith(prefix));
  return hit ? hit.slice(prefix.length) : null;
}

function parseSize() {
  const raw = argValue('win-size');
  if (raw) {
    const m = /^(\d{3,4})x(\d{3,4})$/.exec(raw);
    if (m) return { width: Number(m[1]), height: Number(m[2]) };
  }
  const area = screen.getPrimaryDisplay().workAreaSize;
  return {
    width: Math.min(1440, Math.max(1000, area.width - 24)),
    height: Math.min(920, Math.max(700, area.height - 28)),
  };
}

function createWindow() {
  const { width, height } = parseSize();
  mainWindow = new BrowserWindow({
    width, height, minWidth: 980, minHeight: 680,
    frame: false, show: false, backgroundColor: '#eef3ee',
    accentColor: false,   // 关闭 Windows 11 无边框窗口激活时的系统主题强调色描边（蓝色外框）
    title: '仓颉字幕', icon: path.join(RENDERER_DIR, 'assets', 'icon.png'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true, nodeIntegration: false, sandbox: false, spellcheck: false,
      backgroundThrottling: false,
    },
  });
  Menu.setApplicationMenu(null);
  mainWindow.once('ready-to-show', () => mainWindow.show());
  mainWindow.on('maximize', () => mainWindow.webContents.send('window:maximized', true));
  mainWindow.on('unmaximize', () => mainWindow.webContents.send('window:maximized', false));
  mainWindow.on('closed', () => { killCurrentJob(); mainWindow = null; });
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  mainWindow.webContents.on('will-navigate', (e, url) => {
    if (!url.startsWith('file://')) e.preventDefault();
  });
  mainWindow.loadFile(path.join(RENDERER_DIR, 'index.html'));
  if (process.env.CJ_DEVTOOLS === '1') mainWindow.webContents.openDevTools({ mode: 'detach' });
}

function senderWindow(event) { return BrowserWindow.fromWebContents(event.sender); }
function sendToRenderer(channel, payload) {
  try { if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send(channel, payload); } catch { /* ignore */ }
}
function extOf(p) { return path.extname(p).slice(1).toLowerCase(); }
function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

/** 导出的字幕文件优先放到原视频所在文件夹；视频目录不可写时退回软件目录 output/。
 * 项目/缓存/字体等储存仍全部留在软件目录内。 */
function outputDirForVideo(videoPath) {
  try {
    if (videoPath && typeof videoPath === 'string') {
      const dir = path.dirname(videoPath);
      if (dir && fs.existsSync(dir)) return dir;
    }
  } catch { /* ignore */ }
  return OUTPUT_DIR;
}

/* ----------------------------- 字幕字体库（内置 OFL 开源字体 + 用户安装） ----------------------------- */
const BUILTIN_FONTS = [
  { family: 'Noto Sans SC', label: '思源黑体', hint: '清晰现代 · 默认', file: 'NotoSansSC-VF.ttf', license: 'OFL-1.1', source: 'Noto / Adobe Source Han' },
  { family: 'Noto Serif SC', label: '思源宋体', hint: '典雅书卷 · 旁白', file: 'NotoSerifSC-VF.ttf', license: 'OFL-1.1', source: 'Noto / Adobe Source Han' },
  { family: 'LXGW WenKai', label: '霞鹜文楷', hint: '手写楷体 · 温柔', file: 'LXGWWenKai-Regular.ttf', license: 'OFL-1.1', source: 'LXGW WenKai v1.520' },
  { family: 'Smiley Sans Oblique', label: '得意黑', hint: '现代斜体 · 有活力', file: 'SmileySans-Oblique.ttf', license: 'OFL-1.1', source: 'Smiley Sans v2.0.1' },
  { family: 'ZCOOL XiaoWei', label: '站酷小薇', hint: '文艺宋体 · 书卷气', file: 'ZCOOLXiaoWei-Regular.ttf', license: 'OFL-1.1', source: 'ZCOOL XiaoWei' },
  { family: 'ZCOOL QingKe HuangYou', label: '站酷庆科黄油体', hint: '圆润俏皮 · 活泼', file: 'ZCOOLQingKeHuangYou-Regular.ttf', license: 'OFL-1.1', source: 'ZCOOL QingKe HuangYou' },
  { family: 'Ma Shan Zheng', label: '马善政楷书', hint: '毛笔楷书 · 国风', file: 'MaShanZheng-Regular.ttf', license: 'OFL-1.1', source: 'Ma Shan Zheng' },
  { family: 'Microsoft YaHei', label: '微软雅黑', hint: 'Windows 系统自带', system: true, license: '系统字体（不随软件分发）' },
];

/** 解析 TTF/OTF/TTC 的 name 表，取英文家族名（ASS \\fn 用）；不是合法字体会抛错。 */
function parseFontFamily(filePath) {
  const fd = fs.openSync(filePath, 'r');
  try {
    const head = Buffer.alloc(12);
    if (fs.readSync(fd, head, 0, 12, 0) < 12) throw new Error('字体文件太小');
    let base = 0;
    if (head.toString('latin1', 0, 4) === 'ttcf') {
      const off = Buffer.alloc(4);
      if (fs.readSync(fd, off, 0, 4, 12) < 4) throw new Error('字体集合损坏');
      base = off.readUInt32BE(0);
      if (fs.readSync(fd, head, 0, 12, base) < 12) throw new Error('字体集合损坏');
    }
    const sig = head.toString('hex', 0, 4);
    if (!['00010000', '4f54544f', '74727565'].includes(sig)) throw new Error('仅支持 TTF / OTF 字体');
    const numTables = head.readUInt16BE(4);
    if (numTables < 1 || numTables > 200) throw new Error('字体表数量异常');
    const dir = Buffer.alloc(numTables * 16);
    fs.readSync(fd, dir, 0, dir.length, base + 12);
    let nameOff = -1, nameLen = 0;
    for (let i = 0; i < numTables; i++) {
      if (dir.toString('latin1', i * 16, i * 16 + 4) === 'name') {
        nameOff = dir.readUInt32BE(i * 16 + 8); nameLen = dir.readUInt32BE(i * 16 + 12); break;
      }
    }
    if (nameOff < 0 || !nameLen) throw new Error('字体缺少 name 表');
    const nb = Buffer.alloc(Math.min(nameLen, 2 * 1024 * 1024));
    const got = fs.readSync(fd, nb, 0, nb.length, nameOff);
    if (got < 6) throw new Error('字体 name 表损坏');
    const count = nb.readUInt16BE(2), strOff = nb.readUInt16BE(4);
    let best = null;
    for (let i = 0; i < count; i++) {
      const p = 6 + i * 12;
      if (p + 12 > nb.length) break;
      const plat = nb.readUInt16BE(p), lang = nb.readUInt16BE(p + 4), id = nb.readUInt16BE(p + 6);
      const len = nb.readUInt16BE(p + 8), off = nb.readUInt16BE(p + 10);
      if (![1, 4, 16].includes(id)) continue;
      const start = strOff + off;
      if (start + len > nb.length || len < 2 || len > 2048) continue;
      const raw = nb.subarray(start, start + len);
      let val = '';
      if (plat === 3 || plat === 0) {
        const b = Buffer.from(raw);
        for (let j = 0; j + 1 < b.length; j += 2) { const t = b[j]; b[j] = b[j + 1]; b[j + 1] = t; }
        val = b.toString('utf16le');
      } else if (plat === 1) {
        val = raw.toString('latin1');
      }
      val = val.replace(/\u0000/g, '').trim();
      if (!val) continue;
      // 优先 Windows 英文名（0x409），其次 Unicode、其他语言
      let score = (plat === 3 && lang === 0x409) ? 100 : (plat === 0 ? 70 : (plat === 3 ? 60 : 20));
      if (id === 16) score += 8; else if (id === 4) score -= 6; else if (id === 1) score += 2;
      if (!best || score > best.score) best = { score, val };
    }
    if (!best) throw new Error('字体 name 表没有可识别的家族名');
    const cleaned = best.val.replace(/[,\\{}\r\n\t]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 80);
    if (!cleaned) throw new Error('字体家族名为空');
    return cleaned;
  } finally {
    try { fs.closeSync(fd); } catch { /* ignore */ }
  }
}

async function listFontCatalog() {
  const fonts = [];
  const seen = new Set();
  for (const f of BUILTIN_FONTS) {
    fonts.push({
      id: `builtin:${f.family}`, family: f.family, label: f.label, hint: f.hint,
      builtin: true, system: !!f.system, license: f.license || '', source: f.source || '',
      filePath: f.file ? path.join(FONTS_ASSET_DIR, f.file) : null,
    });
    seen.add(f.family.toLowerCase());
  }
  try {
    await fsp.mkdir(USER_FONTS_DIR, { recursive: true });
    const names = (await fsp.readdir(USER_FONTS_DIR)).filter(n => /\.(ttf|otf|ttc)$/i.test(n)).sort();
    for (const name of names) {
      const full = path.join(USER_FONTS_DIR, name);
      try {
        const family = parseFontFamily(full);
        if (seen.has(family.toLowerCase())) continue;
        seen.add(family.toLowerCase());
        fonts.push({ id: `user:${name}`, family, label: family, hint: '自定义安装', builtin: false, system: false, license: '用户导入', source: name, filePath: full });
      } catch (err) { console.warn('skip invalid font', name, err.message); }
    }
  } catch (err) { console.warn('list fonts failed', err); }
  return fonts;
}

async function importFontFiles(filePaths) {
  const existing = new Set((await listFontCatalog()).map(f => f.family.toLowerCase()));
  const added = []; const errors = [];
  await fsp.mkdir(USER_FONTS_DIR, { recursive: true });
  for (const src of Array.from(filePaths || [])) {
    try {
      const ext = extOf(src);
      if (!['ttf', 'otf', 'ttc'].includes(ext)) throw new Error('仅支持 .ttf / .otf / .ttc 字体文件');
      const st = await fsp.stat(src);
      if (!st.isFile()) throw new Error('不是文件');
      if (st.size > 80 * 1024 * 1024) throw new Error('字体文件超过 80MB 限制');
      const family = parseFontFamily(src);
      if (existing.has(family.toLowerCase())) throw new Error(`字体「${family}」已存在`);
      const safeBase = path.basename(src, path.extname(src)).replace(/[\\/:*?"<>|\r\n\t]+/g, '_').slice(0, 40) || 'font';
      const destName = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}-${safeBase}.${ext}`;
      await fsp.copyFile(src, path.join(USER_FONTS_DIR, destName));
      existing.add(family.toLowerCase());
      added.push({ family, file: destName });
    } catch (err) {
      errors.push(`${path.basename(src)}：${err.message}`);
    }
  }
  return { added, errors };
}

/* ----------------------------- 导出归档（把内核写出的字幕移到视频旁） ----------------------------- */
function copyWithPowerShell(src, dest) {
  // 兜底：部分安全软件会拦截 Electron 的 CopyFile / 写文件，但系统自带的 PowerShell 可正常写入
  return new Promise((resolve, reject) => {
    const ps = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
    const script = 'Copy-Item -LiteralPath $env:CJ_COPY_SRC -Destination $env:CJ_COPY_DST -Force -ErrorAction Stop';
    execFile(ps, ['-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script], {
      windowsHide: true, timeout: 20000,
      env: { ...process.env, CJ_COPY_SRC: src, CJ_COPY_DST: dest },
    }, (err, _stdout, stderr) => {
      if (err) reject(new Error(String(stderr || err.message || err).trim())); else resolve();
    });
  });
}

async function finalizeExportFiles(outputs, targetDir) {
  const final = []; let fallback = false;
  for (const src of outputs || []) {
    const name = path.basename(String(src));
    let dest = path.join(targetDir, name);
    if (path.resolve(src).toLowerCase() === path.resolve(dest).toLowerCase()) { final.push(dest); continue; }
    // 目标目录已有同名文件时追加序号，绝不覆盖已有字幕
    try {
      await fsp.mkdir(targetDir, { recursive: true });
      if (fs.existsSync(dest)) {
        const ext = path.extname(name); const stem = path.basename(name, ext);
        let idx = 1;
        while (fs.existsSync(path.join(targetDir, `${stem} (${idx})${ext}`))) idx++;
        dest = path.join(targetDir, `${stem} (${idx})${ext}`);
      }
    } catch { /* 保持原目标，后续走普通复制 */ }
    let copied = false; let lastErr = null; let method = '';
    try {
      await fsp.mkdir(targetDir, { recursive: true });
      try { await fsp.copyFile(src, dest, fs.constants.COPYFILE_EXCL); copied = true; method = 'copyFile'; } catch (e) { lastErr = e; }
      if (!copied) {
        try { const data = await fsp.readFile(src); await fsp.writeFile(dest, data, { flag: 'wx' }); copied = true; method = 'writeFile'; } catch (e) { lastErr = e; }
      }
      if (!copied) {
        try { await copyWithPowerShell(src, dest); copied = true; method = 'powershell'; } catch (e) { lastErr = e; }
      }
      if (!copied && lastErr) throw lastErr;
      final.push(dest);
      // 仅当来源是软件备用输出目录时，迁移后删除重复文件
      if (path.resolve(path.dirname(src)).toLowerCase() === path.resolve(OUTPUT_DIR).toLowerCase()) {
        try { await fsp.unlink(src); } catch { /* ignore */ }
      }
    } catch (err) {
      fallback = true;
      final.push(src);
      console.warn('finalize export failed', dest, err);
    }
  }
  return { outputs: final, fallback };
}

async function syncProjectExports(projectId, outputs) {
  try {
    const pf = path.join(PROJECTS_DIR, `${projectId}.json`);
    const project = JSON.parse(await fsp.readFile(pf, 'utf8'));
    project.exports = (outputs || []).map(p => ({ format: extOf(p), path: p, at: new Date().toISOString() }));
    project.updatedAt = new Date().toISOString();
    const tmp = pf + '.tmp';
    await fsp.writeFile(tmp, JSON.stringify(project, null, 1), 'utf8');
    await fsp.rename(tmp, pf);
  } catch { /* ignore */ }
}

/* ----------------------------- 媒体探测（ffprobe） ----------------------------- */
function execFileAsync(file, args, opts = {}) {
  return new Promise((resolve, reject) => {
    execFile(file, args, { windowsHide: true, maxBuffer: 12 * 1024 * 1024, timeout: 25000, encoding: 'utf8', ...opts }, (err, stdout, stderr) => {
      if (err) reject(new Error(String(stderr || err.message || err).slice(0, 300))); else resolve({ stdout, stderr });
    });
  });
}

function parseRate(v) {
  try {
    if (!v) return 0;
    if (v.includes('/')) { const [a, b] = v.split('/').map(Number); return b ? +(a / b).toFixed(3) : 0; }
    return +Number(v).toFixed(3);
  } catch { return 0; }
}

async function probeFile(p) {
  try {
    const { stdout } = await execFileAsync(FFPROBE, ['-v', 'error', '-print_format', 'json', '-show_format', '-show_streams', p]);
    const j = JSON.parse(stdout || '{}');
    const streams = j.streams || [];
    const fmt = j.format || {};
    const v = streams.find(s => s.codec_type === 'video' && !(s.disposition && s.disposition.attached_pic)) || streams.find(s => s.codec_type === 'video');
    let width = v ? Number(v.width) || 0 : 0, height = v ? Number(v.height) || 0 : 0;
    let rotation = 0;
    if (v) {
      for (const sd of v.side_data_list || []) if (sd.rotation !== undefined) rotation = parseInt(sd.rotation, 10) || 0;
      if (!rotation && v.tags && v.tags.rotate) rotation = parseInt(v.tags.rotate, 10) || 0;
    }
    if (Math.abs(rotation) % 180 === 90) { const t = width; width = height; height = t; }
    let duration = Number(fmt.duration) || (v && Number(v.duration)) || 0;
    const audios = streams.filter(s => s.codec_type === 'audio');
    let chosen = 0;
    for (let i = 0; i < audios.length; i++) {
      const lang = String((audios[i].tags || {}).language || '').toLowerCase();
      if (['jpn', 'ja', 'jp', 'japanese'].includes(lang)) { chosen = i; break; }
    }
    const audio = audios[chosen];
    return {
      duration: duration > 0 ? +duration.toFixed(3) : null,
      width, height,
      fps: v ? parseRate(v.avg_frame_rate || v.r_frame_rate) : 0,
      videoCodec: v ? v.codec_name || '' : '',
      audioCodec: audio ? audio.codec_name || '' : '',
      hasAudio: audios.length > 0,
      audioStreamIndex: audios.length ? chosen : -1,
      probeError: '',
    };
  } catch (err) {
    return { duration: null, probeError: '无法读取视频信息' };
  }
}

async function statVideo(p) {
  try {
    const st = await fsp.stat(p);
    if (!st.isFile()) return null;
    return { path: p, name: path.basename(p), size: st.size, ext: extOf(p), mtimeMs: st.mtimeMs };
  } catch { return null; }
}

async function collectFromPath(target, out, depth = 0) {
  if (out.length >= 600) return;
  let st;
  try { st = await fsp.stat(target); } catch { return; }
  if (st.isFile()) {
    const ext = extOf(target);
    if (VIDEO_EXTS.has(ext)) out.push({ path: target, name: path.basename(target), size: st.size, ext, mtimeMs: st.mtimeMs });
    return;
  }
  if (!st.isDirectory() || depth > 5) return;
  let entries = [];
  try { entries = await fsp.readdir(target, { withFileTypes: true }); } catch { return; }
  entries.sort((a, b) => a.name.localeCompare(b.name, 'zh-Hans-CN'));
  for (const ent of entries) {
    if (ent.name.startsWith('.') || ent.name === 'node_modules') continue;
    await collectFromPath(path.join(target, ent.name), out, depth + 1);
  }
}

async function probeItems(items) {
  let idx = 0;
  const worker = async () => {
    while (idx < items.length) {
      const it = items[idx++];
      const meta = await probeFile(it.path);
      Object.assign(it, meta);
    }
  };
  await Promise.all(Array.from({ length: Math.min(6, items.length) }, () => worker()));
  return items;
}

/* ----------------------------- Python 内核调用 ----------------------------- */
function workerEnv(extra = {}) {
  const parts = [
    path.join(RUNTIME_DIR, 'bin'), path.join(RUNTIME_DIR, 'cuda12'), path.join(RUNTIME_DIR, 'cuda13'),
    process.env.PATH || process.env.Path || '',
  ];
  return {
    ...process.env, PATH: parts.filter(Boolean).join(';'),
    CJ_ROOT: APP_ROOT, CJ_DATA: DATA_DIR, CJ_OUTPUT: OUTPUT_DIR,
    PYTHONIOENCODING: 'utf-8', PYTHONUNBUFFERED: '1', HF_HUB_OFFLINE: '1',
    ...extra,
  };
}

function makeLineSplitter(onLine) {
  let buf = '';
  return {
    push(chunk) {
      buf += chunk;
      let i;
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).replace(/\r$/, '');
        buf = buf.slice(i + 1);
        if (line.trim()) onLine(line);
      }
    },
    flush() { if (buf.trim()) onLine(buf); buf = ''; },
  };
}

function killProcessTree(child) {
  if (!child || child.exitCode !== null) return;
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
    } else child.kill('SIGKILL');
  } catch {
    try { child.kill(); } catch { /* ignore */ }
  }
}

function killCurrentJob() {
  if (!currentJob) return;
  currentJob.cancelRequested = true;
  killProcessTree(currentJob.child);
}

/** 关闭软件时自动清理缓存：音轨/识别分块/翻译分块/预览代理/任务与日志临时文件等。
 *  保留用户字幕工程(.data/projects)、用户安装字体(.data/fonts)、界面数据(userdata)、模型、导出的字幕文件。 */
function cleanupCacheOnExit() {
  try {
    if (currentJob && currentJob.child && currentJob.child.pid) {
      try {
        if (process.platform === 'win32') {
          execFileSync('taskkill', ['/pid', String(currentJob.child.pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true, timeout: 3000 });
        } else { currentJob.child.kill('SIGKILL'); }
      } catch { /* ignore */ }
    }
  } catch { /* ignore */ }
  const targets = [
    WORK_DIR,                          // 音轨 wav、ASR/MT 分块缓存、预览代理、草稿/原始中间结果
    path.join(DATA_DIR, 'previews'),   // 预览缓存（如存在）
    JOBS_DIR,                          // 任务临时 JSON
    path.join(DATA_DIR, 'crash'),      // 崩溃转储
    path.join(APP_ROOT, '.cache'),     // 临时下载/调试缓存
    path.join(APP_ROOT, 'jieba.cache'),// 分词缓存
    path.join(CORE_DIR, '__pycache__'),// Python 字节码缓存
  ];
  for (const t of targets) {
    try { fs.rmSync(t, { recursive: true, force: true, maxRetries: 8, retryDelay: 120 }); } catch { /* ignore */ }
  }
  // 重新建立空目录，方便下次启动（work 目录本身也不是必须保留）
  try { fs.mkdirSync(WORK_DIR, { recursive: true }); fs.mkdirSync(JOBS_DIR, { recursive: true }); } catch { /* ignore */ }
}

/** 删除某项目整个 work 目录：音频、ASR 分块、语气/翻译/优化分块、预览代理、草稿等全部中间数据。
 *  取消生成时调用，保证下次从零重新生成，绝不复用中断前的任何进度。 */
async function clearProjectWorkCache(projectId) {
  if (!/^[A-Za-z0-9_-]{1,80}$/.test(String(projectId))) throw new Error('无效的项目 ID');
  const target = path.join(DATA_DIR, 'work', projectId);
  let lastErr = null;
  for (let attempt = 0; attempt < 6; attempt++) {
    try {
      await fsp.rm(target, { recursive: true, force: true, maxRetries: 4, retryDelay: 100 });
      if (!fs.existsSync(target)) return true;
      lastErr = new Error('目录仍被占用');
    } catch (err) {
      lastErr = err;
    }
    await new Promise(r => setTimeout(r, 150 * (attempt + 1)));
  }
  throw lastErr || new Error('无法清理中断缓存');
}

async function runPipeline(payload) {
  if (currentJob) throw new Error('已有生成任务正在运行，请等待完成或先取消');
  if (!payload || typeof payload !== 'object') throw new Error('无效的任务参数');
  const projectId = String(payload.projectId || '');
  if (!/^[A-Za-z0-9_-]{1,80}$/.test(projectId)) throw new Error('无效的项目 ID');
  // 上次被取消：先彻底清理该项目的全部中间数据，再允许重新生成（失败则中止本次生成，绝不续用旧缓存）
  if (freshRestartProjects.has(projectId)) {
    try {
      await clearProjectWorkCache(projectId);
      freshRestartProjects.delete(projectId);
    } catch (err) {
      throw new Error('无法清理上次取消留下的临时数据，已中止生成：' + (err && err.message ? err.message : err));
    }
  }
  return new Promise((resolve, reject) => {
    if (currentJob) { reject(new Error('已有生成任务正在运行，请等待完成或先取消')); return; }
    if (!/^[A-Za-z0-9_-]{1,80}$/.test(projectId)) { reject(new Error('无效的项目 ID')); return; }
    const jobId = `${projectId}-${Date.now().toString(36)}`;
    const jobPath = path.join(JOBS_DIR, `${jobId}.json`);
    const job = { ...payload, jobId, outputDir: outputDirForVideo(payload.videoPath) };
    try { fs.writeFileSync(jobPath, JSON.stringify(job), 'utf8'); } catch (err) { reject(new Error('无法写入任务文件：' + err.message)); return; }
    const logPath = path.join(LOGS_DIR, `job-${jobId}.log`);
    const logStream = fs.createWriteStream(logPath, { flags: 'a' });
    let child;
    try {
      child = spawn(PYTHON_EXE, ['-u', path.join(CORE_DIR, 'worker.py'), '--job', jobPath], {
        cwd: APP_ROOT, env: workerEnv(), windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
      });
    } catch (err) { logStream.end(); reject(new Error('无法启动本地识别内核：' + err.message)); return; }
    const jobState = { child, jobId, projectId, taskId: payload.taskId, cancelRequested: false, logPath };
    const workerStartMs = Date.now();
    currentJob = jobState;
    let settled = false;
    let result = null;
    let stderrTail = '';
    const finish = (fn, arg) => {
      if (settled) return; settled = true;
      if (currentJob === jobState) currentJob = null;
      logStream.end();
      fn(arg);
    };
    const stdoutSplitter = makeLineSplitter(line => {
      let msg;
      try { msg = JSON.parse(line); } catch { logStream.write(line + '\n'); return; }
      if (msg.type === 'event') {
        sendToRenderer('pipeline:event', msg.event);
      } else if (msg.type === 'result') {
        result = msg;
      }
    });
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', chunk => stdoutSplitter.push(chunk));
    child.stderr.setEncoding('utf8');
    child.stderr.on('data', chunk => { stderrTail = (stderrTail + chunk).slice(-6000); logStream.write(chunk); });
    child.on('error', err => {
      sendToRenderer('pipeline:event', { type: 'error', projectId, taskId: jobState.taskId, error: '无法启动本地识别内核：' + err.message });
      finish(reject, new Error('无法启动本地识别内核：' + err.message));
    });
    child.on('close', code => {
      stdoutSplitter.flush();
      if (jobState.cancelRequested) {
        // 取消后彻底清除本次中断生成的全部中间数据（音频、ASR/tone/MT/polish 分块、草稿、预览代理等）；
        // 等删除完成后再通知渲染层“已取消”，确保紧接着点击开始生成时一定从头开始。
        const finishCancelled = () => {
          sendToRenderer('pipeline:event', { type: 'cancelled', projectId, taskId: jobState.taskId });
          finish(reject, new Error('已取消生成（已清除本次中断的数据，下次将从头重新生成）'));
        };
        clearProjectWorkCache(projectId).then(() => {
          // 不在这里删除 freshRestartProjects：保留到下一次 runPipeline 启动前再清一次（幂等），
          // 确保无论取消清理是否完整、或 work 目录里残留了什么，下次点生成一定从零开始。
          finishCancelled();
        }).catch(err => {
          // 保留 freshRestartProjects 标记：下次 runPipeline 会再次强制清理，清理不成功就不允许续跑
          logStream.write(`cancel cleanup failed: ${err && err.message || err}\n`);
          finishCancelled();
        });
        return;
      }
      const completeSuccess = () => {
        // 字幕导出文件放到原视频所在文件夹；若该目录不可写则保留在软件目录 output/
        const targetDir = outputDirForVideo(payload.videoPath);
        finalizeExportFiles(result.outputs || [], targetDir).then(async fin => {
          result.outputs = fin.outputs;
          result.outputFallback = fin.fallback;
          await syncProjectExports(projectId, fin.outputs);
          sendToRenderer('pipeline:event', { type: 'finished', projectId, taskId: jobState.taskId, ok: true });
          finish(resolve, result);
        }).catch(err => {
          const msg = '字幕归档失败：' + (err.message || err);
          sendToRenderer('pipeline:event', { type: 'error', projectId, taskId: jobState.taskId, error: msg });
          finish(reject, new Error(msg));
        });
      };
      if (result && result.ok && code === 0) {
        completeSuccess();
      } else {
        // 第三方 llama.cpp/CUDA 原生库可能在 pipeline 返回/析构阶段崩溃（0xe06d7363 / 0xc0000409），
        // 但此前的项目文件、预览和 last_result 已全部落盘。仅当完成标记晚于本次任务启动且项目文件已更新时，才恢复为成功。
        let recovered = null;
        try {
          const markerFile = path.join(WORK_DIR, projectId, 'last_result.json');
          const projectFile = path.join(PROJECTS_DIR, `${projectId}.json`);
          if (!(result && result.ok === false) && fs.existsSync(markerFile) && fs.existsSync(projectFile)) {
            const marker = JSON.parse(fs.readFileSync(markerFile, 'utf8'));
            const finishedMs = Date.parse(marker.finishedAt || '');
            const projectStat = fs.statSync(projectFile);
            if (Number.isFinite(finishedMs) && finishedMs >= workerStartMs - 5000 && projectStat.mtimeMs >= workerStartMs - 5000 && marker.ok !== false) {
              const project = JSON.parse(fs.readFileSync(projectFile, 'utf8'));
              recovered = {
                type: 'result', ok: true, projectId, taskId: jobState.taskId,
                mode: payload.mode === 'manual' ? 'manual' : 'auto',
                cueCount: marker.cueCount || (project.cues || []).length,
                outputs: Array.isArray(marker.outputs) ? marker.outputs : [],
                outputFallback: !!marker.outputFallback,
                previewPath: marker.previewPath || (project.preview && project.preview.path) || null,
                duration: marker.duration !== undefined ? marker.duration : (project.duration || 0),
                elapsed: marker.elapsed || 0, stageTimes: marker.stageTimes || {},
                projectFile, recoveredAfterWorkerCrash: true,
              };
            }
          }
        } catch { /* recovery is best-effort only */ }
        if (recovered) {
          result = recovered;
          try { logStream.write(`worker exited with ${code} after artifacts were completed; recovered success from last_result.json\n`); } catch { /* ignore */ }
          completeSuccess();
          return;
        }
        const errMsg = (result && result.error) || `识别内核异常退出（代码 ${code}）`;
        sendToRenderer('pipeline:event', { type: 'error', projectId, taskId: jobState.taskId, error: errMsg });
        finish(reject, new Error(errMsg));
      }
    });
  });
}

function runExport(projectId, formats, outputDir) {
  return new Promise((resolve, reject) => {
    const args = ['-u', path.join(CORE_DIR, 'worker.py'), '--export', projectId, '--format', formats.join(','), '--output-dir', outputDir || OUTPUT_DIR];
    let child;
    try {
      child = spawn(PYTHON_EXE, args, { cwd: APP_ROOT, env: workerEnv(), windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    } catch (err) { reject(new Error('无法启动导出进程：' + err.message)); return; }
    let result = null;
    let errTail = '';
    const splitter = makeLineSplitter(line => {
      try { const msg = JSON.parse(line); if (msg.type === 'result') result = msg; } catch { /* ignore */ }
    });
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', c => splitter.push(c));
    child.stderr.setEncoding('utf8');
    child.stderr.on('data', c => { errTail = (errTail + c).slice(-2000); });
    child.on('error', err => reject(new Error('无法启动导出进程：' + err.message)));
    child.on('close', code => {
      splitter.flush();
      if (result && result.ok) {
        finalizeExportFiles(result.outputs || [], outputDir || OUTPUT_DIR).then(fin => {
          result.outputs = fin.outputs;
          result.fallback = fin.fallback;
          resolve(result);
        }).catch(err => reject(new Error('字幕归档失败：' + (err.message || err))));
      } else reject(new Error((result && result.error) || `导出失败（代码 ${code}）`));
    });
  });
}

function runRelayout(projectId, lineMode) {
  return new Promise((resolve, reject) => {
    const mode = lineMode === 'single' ? 'single' : 'double';
    const args = ['-u', path.join(CORE_DIR, 'worker.py'), '--relayout', projectId, '--line-mode', mode];
    let child;
    try {
      child = spawn(PYTHON_EXE, args, { cwd: APP_ROOT, env: workerEnv(), windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    } catch (err) { reject(new Error('无法启动排版进程：' + err.message)); return; }
    let result = null; let errTail = '';
    const splitter = makeLineSplitter(line => {
      let msg; try { msg = JSON.parse(line); } catch { return; }
      if (msg.type === 'event') sendToRenderer('pipeline:event', msg.event);
      else if (msg.type === 'result') result = msg;
    });
    child.stdout.setEncoding('utf8'); child.stdout.on('data', c => splitter.push(c));
    child.stderr.setEncoding('utf8'); child.stderr.on('data', c => { errTail = (errTail + c).slice(-2000); });
    child.on('error', err => reject(new Error('无法启动排版进程：' + err.message)));
    child.on('close', code => {
      splitter.flush();
      if (result && result.ok) resolve(result);
      else reject(new Error((result && result.error) || `重新排版失败（代码 ${code}）${errTail ? '：' + errTail.slice(-200) : ''}`));
    });
  });
}

function ensurePreview(projectId, videoPath) {
  if (!/^[A-Za-z0-9_-]{1,80}$/.test(String(projectId))) return Promise.reject(new Error('无效的项目 ID'));
  const out = path.join(DATA_DIR, 'work', projectId, 'preview.mp4');
  try { if (fs.statSync(out).size > 4096) return Promise.resolve({ url: pathToFileURL(out).href, path: out, cached: true }); } catch { /* not ready */ }
  if (previewJobs.has(projectId)) return previewJobs.get(projectId);
  const p = new Promise((resolve, reject) => {
    fs.mkdirSync(path.dirname(out), { recursive: true });
    let child;
    try {
      child = spawn(PYTHON_EXE, ['-u', path.join(CORE_DIR, 'worker.py'), '--preview', videoPath, '--out', out, '--project-id', projectId], {
        cwd: APP_ROOT, env: workerEnv(), windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
      });
    } catch (err) { reject(new Error('无法启动预览生成：' + err.message)); return; }
    let result = null;
    let errTail = '';
    const splitter = makeLineSplitter(line => {
      let msg; try { msg = JSON.parse(line); } catch { return; }
      if (msg.type === 'event') sendToRenderer('pipeline:event', msg.event);
      else if (msg.type === 'result') result = msg;
    });
    child.stdout.setEncoding('utf8'); child.stdout.on('data', c => splitter.push(c));
    child.stderr.setEncoding('utf8'); child.stderr.on('data', c => { errTail = (errTail + c).slice(-2000); });
    child.on('error', err => reject(new Error('无法启动预览生成：' + err.message)));
    child.on('close', code => {
      splitter.flush();
      if (result && result.ok) resolve({ url: pathToFileURL(out).href, path: out, cached: false });
      else reject(new Error((result && result.error) || `生成预览失败（代码 ${code}）`));
    });
  }).finally(() => previewJobs.delete(projectId));
  previewJobs.set(projectId, p);
  return p;
}

/* ----------------------------- IPC ----------------------------- */
function setupIpc() {
  // 只读：每次请求重新解密并校验完整性；无任何写入/更新/替换受保护信息的通道
  ipcMain.handle('branding:get', async () => loadProtectedBranding());
  ipcMain.handle('win:minimize', e => { const w = senderWindow(e); if (w) w.minimize(); });
  ipcMain.handle('win:toggleMaximize', e => { const w = senderWindow(e); if (!w) return; if (w.isMaximized()) w.unmaximize(); else w.maximize(); });
  ipcMain.handle('win:close', e => { const w = senderWindow(e); if (w) w.close(); });
  ipcMain.handle('win:isMaximized', e => { const w = senderWindow(e); return !!w && w.isMaximized(); });

  ipcMain.handle('dialog:pickVideos', async e => {
    const w = senderWindow(e);
    const res = await dialog.showOpenDialog(w, {
      title: '导入视频', properties: ['openFile', 'multiSelections'],
      filters: [{ name: '视频文件', extensions: [...VIDEO_EXTS] }, { name: '所有文件', extensions: ['*'] }],
    });
    return res.canceled ? [] : res.filePaths;
  });
  ipcMain.handle('dialog:pickFolder', async e => {
    const w = senderWindow(e);
    const res = await dialog.showOpenDialog(w, { title: '选择视频文件夹', properties: ['openDirectory'] });
    return res.canceled ? null : res.filePaths[0];
  });
  ipcMain.handle('files:expand', async (_e, paths) => {
    const out = [];
    if (!Array.isArray(paths)) return out;
    for (const p of paths) {
      if (typeof p !== 'string' || !p) continue;
      await collectFromPath(p, out);
    }
    const seen = new Set();
    const uniq = out.filter(v => { const key = v.path.toLowerCase(); if (seen.has(key)) return false; seen.add(key); return true; });
    await probeItems(uniq);
    return uniq;
  });

  ipcMain.handle('app:getModelStatus', async () => {
    try {
      const manifest = JSON.parse(await fsp.readFile(path.join(MODELS_DIR, 'manifest.json'), 'utf8'));
      const status = JSON.parse(await fsp.readFile(path.join(MODELS_DIR, 'status.json'), 'utf8'));
      const models = [];
      for (const m of manifest.models || []) {
        let size = 0;
        let present = true;
        for (const f of m.files || []) {
          size += f.size || 0;
          try {
            const st = await fsp.stat(path.join(MODELS_DIR, m.dir, f.name));
            if (st.size !== f.size) present = false;
          } catch { present = false; }
        }
        models.push({
          key: m.key, group: m.group, label: m.label, license: m.license, role: m.role, dir: m.dir,
          size, state: status.models && status.models[m.key] ? status.models[m.key].state : (present ? 'done' : 'missing'), present,
        });
      }
      const totalBytes = models.reduce((s, m) => s + m.size, 0);
      const allDone = models.length > 0 && models.every(m => m.state === 'done' && m.present);
      return { ready: allDone, state: allDone ? 'done' : 'incomplete', totalBytes, models, updatedAt: status.updatedAt || null };
    } catch (err) {
      return { ready: false, state: 'unknown', totalBytes: 0, models: [], error: String(err.message || err) };
    }
  });

  // 实时硬件状态：给「并行加速」下的资源估算提供本机当前显存/内存，不用固定假数据。
  const _hwSizeCache = new Map();
  function _hwPathSizeBytes(relPath) {
    if (_hwSizeCache.has(relPath)) return _hwSizeCache.get(relPath);
    const full = path.join(MODELS_DIR, relPath);
    let total = 0;
    try {
      const st = fs.statSync(full);
      if (st.isDirectory()) {
        const stack = [full];
        while (stack.length) {
          const dir = stack.pop();
          for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
            const fp = path.join(dir, ent.name);
            if (ent.isDirectory()) stack.push(fp);
            else { try { total += fs.statSync(fp).size; } catch { /* ignore */ } }
          }
        }
      } else total = st.size;
    } catch { /* model missing -> 0 */ }
    _hwSizeCache.set(relPath, total);
    return total;
  }
  function _queryNvidiaSmi() {
    return new Promise((resolve) => {
      const exe = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'nvidia-smi.exe');
      const args = ['--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu', '--format=csv,noheader,nounits'];
      try {
        execFile(exe, args, { timeout: 3500, windowsHide: true, maxBuffer: 64 * 1024 }, (err, stdout) => {
          if (err) { resolve({ available: false, error: String(err.message || err).slice(0, 160) }); return; }
          const line = String(stdout || '').split(/\r?\n/).map(x => x.trim()).find(Boolean);
          if (!line) { resolve({ available: false, error: 'nvidia-smi 没有返回显卡数据' }); return; }
          const parts = line.split(',').map(x => x.trim());
          const total = Number(parts[1]), used = Number(parts[2]), free = Number(parts[3]);
          if (![total, used, free].every(Number.isFinite)) { resolve({ available: false, error: '无法解析 nvidia-smi 输出' }); return; }
          const util = parts[4] !== undefined && parts[4] !== '' ? Number(parts[4]) : null;
          resolve({ available: true, name: parts[0] || 'NVIDIA GPU', totalGb: total / 1024, usedGb: used / 1024, freeGb: free / 1024, utilizationPct: Number.isFinite(util) ? util : null });
        });
      } catch (err) { resolve({ available: false, error: String(err && err.message || err) }); }
    });
  }
  let _hwStatusPromise = null;
  ipcMain.handle('hardware:getStatus', async () => {
    if (_hwStatusPromise) return _hwStatusPromise;
    _hwStatusPromise = (async () => {
      const gpu = await _queryNvidiaSmi();
      let ram = { available: false };
      try {
        const total = os.totalmem(), free = os.freemem();
        if (Number.isFinite(total) && total > 0) ram = { available: true, totalGb: total / 1073741824, freeGb: free / 1073741824, usedGb: Math.max(0, total - free) / 1073741824 };
      } catch { /* ignore */ }
      const asrDirs = {
        'faster-whisper-large-v3-turbo': 'asr/faster-whisper-large-v3-turbo',
        'faster-whisper-large-v3': 'asr/faster-whisper-large-v3',
        'kotoba-whisper-v2.0-faster': 'asr/kotoba-whisper-v2.0-faster',
      };
      const mtFiles = {
        'Hy-MT3-7B-Q4_K_M': 'translation/Hy-MT3-7B-GGUF/Hy-MT3-7B-Q4_K_M.gguf',
        'Hy-MT3-7B-Q8_0': 'translation/Hy-MT3-7B-GGUF/Hy-MT3-7B-Q8_0.gguf',
        'Hy-MT3-1.8B-Q8_0': 'translation/Hy-MT3-1.8B-GGUF/Hy-MT3-1.8B-Q8_0.gguf',
      };
      const asrGb = {}; for (const [id, rel] of Object.entries(asrDirs)) asrGb[id] = _hwPathSizeBytes(rel) / 1073741824;
      const mtGb = {}; for (const [id, rel] of Object.entries(mtFiles)) mtGb[id] = _hwPathSizeBytes(rel) / 1073741824;
      const reviewerGb = _hwPathSizeBytes('translation/Qwen3-8B-heretic-GGUF/Qwen3-8B-heretic-Q4_K_M.gguf') / 1073741824;
      return { timestamp: Date.now(), gpu, ram, models: { asr: asrGb, mt: mtGb, reviewerGb }, reserveGb: 0.35 };
    })();
    try { return await _hwStatusPromise; } finally { _hwStatusPromise = null; }
  });

  ipcMain.handle('app:getInfo', async () => ({
    name: '仓颉字幕', version: '0.40.0', stage: '本地离线运行',
    rootDir: APP_ROOT, modelsDir: MODELS_DIR, outputDir: OUTPUT_DIR, dataDir: DATA_DIR,
    isPackaged: app.isPackaged, platform: process.platform,
    versions: { electron: process.versions.electron, chrome: process.versions.chrome, node: process.versions.node },
  }));

  async function openFolderSafe(target, opts) {
    const create = !opts || opts.create !== false;
    const raw = typeof target === 'string' ? target.trim() : '';
    if (!raw) return '路径为空';
    let dir;
    try { dir = path.resolve(raw); } catch { return '无效路径'; }
    try {
      const before = await fsp.stat(dir).catch(() => null);
      if (!before) {
        if (!create) return '文件夹不存在：' + dir;
        await fsp.mkdir(dir, { recursive: true });
      } else if (!before.isDirectory()) {
        return '不是文件夹：' + dir;
      }
      const st = await fsp.stat(dir);
      if (!st.isDirectory()) return '不是文件夹：' + dir;
      await fsp.access(dir, fs.constants.R_OK);
    } catch (err) {
      return '文件夹不存在或无法访问：' + dir;
    }
    try {
      const err = await shell.openPath(dir);
      return err ? '系统无法打开文件夹：' + err : '';
    } catch (err) {
      return '系统无法打开文件夹：' + String(err && err.message || err);
    }
  }
  async function revealInFolderSafe(target) {
    const raw = typeof target === 'string' ? target.trim() : '';
    if (!raw) return { ok: false, error: '路径为空' };
    let p;
    try { p = path.resolve(raw); } catch { return { ok: false, error: '无效路径' }; }
    let dir = '';
    try {
      const st = await fsp.stat(p);
      if (st.isDirectory()) dir = p;
      else if (st.isFile()) dir = path.dirname(p);
    } catch { /* 导出文件可能已被移动或删除，尝试打开最近仍存在的上级目录 */ }
    if (!dir) {
      let cur = path.dirname(p);
      for (let i = 0; i < 5; i++) {
        try { const st = await fsp.stat(cur); if (st.isDirectory()) { dir = cur; break; } } catch {}
        const up = path.dirname(cur);
        if (up === cur) break;
        cur = up;
      }
    }
    if (!dir) return { ok: false, error: '文件或所在文件夹不存在' };
    const err = await openFolderSafe(dir, { create: false });
    if (err) return { ok: false, error: err };
    return { ok: true, path: dir };
  }
  ipcMain.handle('shell:openOutput', async () => openFolderSafe(OUTPUT_DIR, { create: true }));
  ipcMain.handle('shell:openModels', async () => openFolderSafe(MODELS_DIR, { create: true }));
  ipcMain.handle('shell:openData', async () => openFolderSafe(DATA_DIR, { create: true }));
  ipcMain.handle('legal:open', async (_e, name) => {
    const allowed = { terms: '用户协议.txt', privacy: '隐私政策.txt', disclaimer: '免责声明.txt' };
    const file = allowed[String(name || '')];
    if (!file) return '不支持的文档类型';
    const fp = path.join(LEGAL_DIR, file);
    if (!fs.existsSync(fp)) return '找不到法律文档：' + file;
    try { const err = await shell.openPath(fp); return err ? '系统无法打开法律文档：' + err : ''; }
    catch (err) { return '系统无法打开法律文档：' + String(err && err.message || err); }
  });
  ipcMain.handle('legal:read', async (_e, name) => {
    const allowed = { terms: '用户协议.txt', privacy: '隐私政策.txt', disclaimer: '免责声明.txt' };
    const titles = { terms: '用户协议', privacy: '隐私政策', disclaimer: '免责声明' };
    const file = allowed[String(name || '')];
    if (!file) return { ok: false, error: '不支持的文档类型' };
    try {
      const content = await fsp.readFile(path.join(LEGAL_DIR, file), 'utf8');
      return { ok: true, title: titles[String(name)] || file, content };
    } catch (err) {
      return { ok: false, error: '找不到法律文档：' + file };
    }
  });
  ipcMain.handle('shell:showItemInFolder', async (_e, p) => revealInFolderSafe(p));

  // ------- 内核流水线 -------
  ipcMain.handle('pipeline:preflight', async (_e, payload) => {
    try {
      const preset = (payload && payload.preset && typeof payload.preset === 'object') ? payload.preset : {};
      const fastMode = !!(payload && payload.fastMode);
      const gpu = await _queryNvidiaSmi();
      let ram = { available: false };
      try {
        const total = os.totalmem(), free = os.freemem();
        if (Number.isFinite(total) && total > 0) ram = { available: true, totalGb: total / 1073741824, freeGb: free / 1073741824, usedGb: Math.max(0, total - free) / 1073741824 };
      } catch { /* ignore */ }
      const modelFileGb = (rel) => { try { const st = fs.statSync(path.join(MODELS_DIR, rel)); return st.isFile() ? st.size / 1073741824 : 0; } catch { return 0; } };
      const sizes = { asr: {}, mt: {}, reviewerGb: modelFileGb(REVIEW_FILE) };
      for (const [id, rel] of Object.entries(ASR_FILES)) sizes.asr[id] = modelFileGb(rel);
      for (const [id, rel] of Object.entries(MT_FILES)) sizes.mt[id] = modelFileGb(rel);
      return evaluatePreflight({ preset, fastMode, gpu, ram, sizes });
    } catch (err) {
      return {
        ok: false, generatedAt: Date.now(), stages: [],
        issues: [{ type: 'probe', message: '生成前环境检测失败：' + String(err && err.message || err) }],
        preset: {}, available: {}, required: {},
      };
    }
  });
  ipcMain.handle('pipeline:run', async (_e, payload) => runPipeline(payload));
  ipcMain.handle('pipeline:cancel', async () => {
    if (!currentJob) return { ok: false, message: '当前没有运行中的任务' };
    currentJob.cancelRequested = true;
    // 立刻打上“必须从头生成”标记，即便清理失败或竞态，下一次 runPipeline 也会先强制清空该项目的 work 目录
    freshRestartProjects.add(currentJob.projectId);
    killProcessTree(currentJob.child);
    return { ok: true };
  });

  // ------- 字幕项目 -------
  // ------- 直接导入字幕文件（ASS / SSA / SRT）到编辑器 -------
  function _subTimeToSec(raw) {
    const m = String(raw || '').trim().match(/^(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?$/);
    if (!m) return NaN;
    const h = Number(m[1] || 0), mi = Number(m[2]), se = Number(m[3]);
    let frac = 0;
    if (m[4] != null) frac = Number(('0.' + m[4].padEnd(3, '0')).slice(0, 5));
    return h * 3600 + mi * 60 + se + frac;
  }
  function _stripHtmlEntities(t) {
    return String(t || '').replace(/&nbsp;/gi, ' ').replace(/&amp;/gi, '&').replace(/&lt;/gi, '<').replace(/&gt;/gi, '>').replace(/&quot;/gi, '"').replace(/&#39;|&apos;/gi, "'");
  }
  function _cleanImportedAssText(t) {
    return String(t || '')
      .replace(/\{[^}]*\}/g, '')
      .replace(/\\[Nn]/g, '\n')
      .replace(/\\h/g, ' ')
      .replace(/\r/g, '')
      .split('\n').map(x => x.trim()).filter(Boolean).join('\n').trim();
  }
  function _cleanImportedSrtText(t) {
    return _stripHtmlEntities(String(t || '').replace(/<br\s*\/?>/gi, '\n').replace(/<\/?[^>]+>/g, '').replace(/\r/g, ''))
      .split('\n').map(x => x.trim()).filter(Boolean).join('\n').trim();
  }
  function _assColorToHex(raw) {
    const m = String(raw || '').match(/&H([0-9A-Fa-f]{6,8})/);
    if (!m) return null;
    const hex = m[1].padStart(8, '0').slice(-8);
    const blue = hex.slice(2, 4), green = hex.slice(4, 6), red = hex.slice(6, 8);
    return ('#' + red + green + blue).toUpperCase();
  }
  function _parseAssSubtitle(text) {
    const lines = String(text || '').replace(/^\uFEFF/, '').split(/\r?\n/);
    const cues = [];
    let playResX = 0, playResY = 0;
    let section = '';
    let styleFormat = null, defaultStyle = null;
    let eventFormat = null;
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) continue;
      if (/^\[.*\]$/.test(line)) { section = line.toLowerCase(); continue; }
      if (section === '[script info]') {
        const mx = line.match(/^PlayResX\s*:\s*(\d+)/i); if (mx) playResX = Number(mx[1]) || 0;
        const my = line.match(/^PlayResY\s*:\s*(\d+)/i); if (my) playResY = Number(my[1]) || 0;
        continue;
      }
      if (section.includes('styles')) {
        if (/^Format\s*:/i.test(line)) { styleFormat = line.slice(line.indexOf(':') + 1).split(',').map(x => x.trim().toLowerCase()); continue; }
        if (/^Style\s*:/i.test(line)) {
          const vals = line.slice(line.indexOf(':') + 1).split(',');
          const fields = styleFormat || ['name','fontname','fontsize','primarycolour','secondarycolour','outlinecolour','backcolour','bold','italic','underline','strikeout','scalex','scaley','spacing','angle','borderstyle','outline','shadow','alignment','marginl','marginr','marginv','encoding'];
          const rec = {}; fields.forEach((f, i) => { rec[f] = (vals[i] ?? '').trim(); });
          if (!defaultStyle || String(rec.name || '').toLowerCase() === 'default') defaultStyle = rec;
        }
        continue;
      }
      if (!section.includes('events')) continue;
      if (/^Format\s*:/i.test(line)) { eventFormat = line.slice(line.indexOf(':') + 1).split(',').map(x => x.trim().toLowerCase()); continue; }
      if (!/^Dialogue\s*:/i.test(line)) continue;
      const fields = eventFormat || ['layer','start','end','style','name','marginl','marginr','marginv','effect','text'];
      const vals = line.slice(line.indexOf(':') + 1).split(',');
      // Text 字段允许包含逗号：按 Format 字段数保留后续全部内容
      const rec = {};
      for (let i = 0; i < fields.length; i++) rec[fields[i]] = i === fields.length - 1 ? vals.slice(i).join(',').trim() : String(vals[i] ?? '').trim();
      const st = _subTimeToSec(rec.start), en = _subTimeToSec(rec.end);
      if (!Number.isFinite(st) || !Number.isFinite(en) || en <= st) continue;
      const txt = _cleanImportedAssText(rec.text);
      if (!txt) continue;
      cues.push({ start: st, end: en, text: txt });
    }
    const style = { font: 'Noto Sans SC', fontSize: 44, outlineWidth: 3.0, textColor: '#FFFFFF', outlineColor: '#1E2A26', bold: false, italic: false, underline: false, align: 'center', valign: 'bottom' };
    if (defaultStyle) {
      const refH = playResY > 0 ? playResY : 1080;
      const fam = String(defaultStyle.fontname || '').trim();
      if (fam && fam.length <= 80) style.font = fam;
      const fs = Number(defaultStyle.fontsize); if (Number.isFinite(fs) && fs > 0) style.fontSize = Math.max(12, Math.min(160, Math.round(fs * 1080 / refH)));
      const ow = Number(defaultStyle.outline); if (Number.isFinite(ow) && ow >= 0) style.outlineWidth = Math.max(0, Math.min(20, Math.round(ow * 1080 / refH * 10) / 10));
      const tc = _assColorToHex(defaultStyle.primarycolour); if (tc) style.textColor = tc;
      const oc = _assColorToHex(defaultStyle.outlinecolour); if (oc) style.outlineColor = oc;
      style.bold = Number(defaultStyle.bold) !== 0; style.italic = Number(defaultStyle.italic) !== 0; style.underline = Number(defaultStyle.underline) !== 0;
      const al = Number(defaultStyle.alignment);
      if (al >= 1 && al <= 9) {
        const col = ((al - 1) % 3); const row = Math.floor((al - 1) / 3);
        style.align = col === 0 ? 'left' : col === 2 ? 'right' : 'center';
        style.valign = row === 0 ? 'bottom' : row === 1 ? 'middle' : 'top';
      }
    }
    return { cues, style, playResX, playResY, format: 'ass' };
  }
  function _parseSrtSubtitle(text) {
    const blocks = String(text || '').replace(/^\uFEFF/, '').replace(/\r\n/g, '\n').replace(/\r/g, '\n').split(/\n{2,}/);
    const cues = [];
    for (const block of blocks) {
      const lines = block.split('\n').map(x => x.trim()).filter((x, i, a) => !(i === 0 && x === ''));
      if (!lines.length) continue;
      const ti = lines.findIndex(l => l.includes('-->'));
      if (ti < 0) continue;
      const tm = lines[ti].match(/^\s*(.+?)\s*-->\s*(.+?)(?:\s+(?:X1:|line:|position:|align:|size:).*)?\s*$/i);
      if (!tm) continue;
      const st = _subTimeToSec(tm[1].trim()), en = _subTimeToSec(tm[2].trim());
      if (!Number.isFinite(st) || !Number.isFinite(en) || en <= st) continue;
      const txt = _cleanImportedSrtText(lines.slice(ti + 1).join('\n'));
      if (!txt) continue;
      cues.push({ start: st, end: en, text: txt });
    }
    return { cues, playResX: 0, playResY: 0, format: 'srt' };
  }
  ipcMain.handle('subtitle:pickFile', async e => {
    const w = senderWindow(e);
    const res = await dialog.showOpenDialog(w, {
      title: '导入字幕文件', properties: ['openFile'],
      filters: [{ name: '字幕文件（ASS / SSA / SRT）', extensions: ['ass', 'ssa', 'srt'] }, { name: '所有文件', extensions: ['*'] }],
    });
    return res.canceled || !res.filePaths.length ? '' : res.filePaths[0];
  });
  ipcMain.handle('subtitle:import', async (_e, payload) => {
    try {
      const subtitlePath = String(payload && payload.subtitlePath || '');
      const videoPath = String(payload && payload.videoPath || '');
      if (!subtitlePath || !fs.existsSync(subtitlePath)) return { ok: false, error: '找不到选择的字幕文件' };
      const ext = extOf(subtitlePath);
      if (!['ass', 'ssa', 'srt'].includes(ext)) return { ok: false, error: '目前支持导入 ASS / SSA / SRT 字幕文件' };
      const st = fs.statSync(subtitlePath);
      if (!st.isFile() || st.size > 30 * 1024 * 1024) return { ok: false, error: '字幕文件无效或过大（最大 30MB）' };
      const raw = fs.readFileSync(subtitlePath, 'utf8');
      const parsed = ext === 'srt' ? _parseSrtSubtitle(raw) : _parseAssSubtitle(raw);
      if (!parsed.cues.length) return { ok: false, error: '没有在文件中解析到有效字幕，请确认文件格式正确' };
      if (parsed.cues.length > 50000) return { ok: false, error: '字幕条数超过 50000 条，暂不支持导入' };
      parsed.cues.sort((a, b) => (a.start - b.start) || (a.end - b.end));
      let hasVideo = false, videoInfo = null;
      if (videoPath) {
        if (!fs.existsSync(videoPath)) return { ok: false, error: '选择的视频文件不存在' };
        let vs; try { vs = fs.statSync(videoPath); } catch { vs = null; }
        if (!vs || !vs.isFile()) return { ok: false, error: '选择的视频文件无效' };
        videoInfo = await probeFile(videoPath);
        hasVideo = true;
      }
      const maxEnd = parsed.cues.reduce((m, c) => Math.max(m, c.end), 0);
      const width = hasVideo && videoInfo && videoInfo.width ? Number(videoInfo.width) : (parsed.playResX || 1920);
      const height = hasVideo && videoInfo && videoInfo.height ? Number(videoInfo.height) : (parsed.playResY || 1080);
      const duration = Math.max(hasVideo && videoInfo && videoInfo.duration ? Number(videoInfo.duration) : 0, maxEnd + 0.5, 1);
      const baseStyle = { font: 'Noto Sans SC', fontSize: 44, textColor: '#FFFFFF', outlineColor: '#1E2A26', outlineWidth: 3.0, bold: false, italic: false, underline: false, opacity: 1.0, align: 'center', valign: 'bottom', posX: null, posY: null, fadeIn: false, fadeInDuration: 0.30, fadeOut: false, fadeOutDuration: 0.30 };
      const defaultStyle = { ...baseStyle, ...parsed.style };
      const fsScale = height / 1080.0; const fontPx = Math.max(1, Number(defaultStyle.fontSize || 44) * fsScale); const outlinePx = Math.max(0, Number(defaultStyle.outlineWidth || 0) * fsScale);
      const layoutMaxChars = Math.max(4, Math.floor((width * 0.878 - 2 * outlinePx) / fontPx));
      const imported = parsed.cues.map((c, i) => {
        const dur = Math.max(0.001, c.end - c.start); const chars = String(c.text).replace(/\s+/g, '').length;
        return { id: `c${String(i + 1).padStart(4, '0')}`, start: Math.round(c.start * 1000) / 1000, end: Math.round(c.end * 1000) / 1000, ja: '', text: c.text, tone: '', style: {}, locked: [], track: 0, flags: [], cps: Math.round((chars / dur) * 100) / 100 };
      });
      const projectId = `import-${Date.now().toString(36)}-${crypto.randomBytes(2).toString('hex')}`;
      const now = new Date().toISOString();
      const title = path.basename(hasVideo ? videoPath : subtitlePath, path.extname(hasVideo ? videoPath : subtitlePath));
      const hasNewline = imported.some(c => c.text.includes('\n'));
      const project = {
        schema: 1, id: projectId, title, videoPath: hasVideo ? videoPath : '', videoName: hasVideo ? path.basename(videoPath) : path.basename(subtitlePath),
        width, height, fps: hasVideo && videoInfo && videoInfo.fps ? videoInfo.fps : 0, duration: Math.round(duration * 1000) / 1000,
        sourceLang: '', targetLang: 'zh', createdAt: now, updatedAt: now, presetId: 'import', presetName: hasVideo ? '导入字幕 + 视频' : '导入字幕（无视频）', models: {},
        defaultStyle, trackStyles: {}, exportFont: '', leadSeconds: 0, leadApplied: 0,
        qualityAudit: { vadAvailable: false, silenced: [], duplicates: [], missedSpeech: [], counts: {} }, reviewer: { model: '', stats: null },
        presetSnapshot: { maxChars: layoutMaxChars, maxLines: hasNewline ? 2 : 1, maxCps: 14, minDuration: 0.4 },
        lineMode: hasNewline ? 'double' : 'single', cues: imported, flags: {},
        preview: { path: null, ready: false }, exports: [], importedSubtitle: { sourcePath: subtitlePath, format: ext, hasVideo, importedAt: now },
      };
      const dest = path.join(PROJECTS_DIR, `${projectId}.json`);
      await fsp.writeFile(dest, JSON.stringify(project), 'utf8');
      return { ok: true, projectId, cueCount: imported.length, format: ext, hasVideo, project };
    } catch (err) {
      return { ok: false, error: String(err && err.message || err) };
    }
  });

  ipcMain.handle('subtitle:attachVideo', async (_e, payload) => {
    try {
      const projectId = String(payload && payload.projectId || '');
      const videoPath = String(payload && payload.videoPath || '');
      if (!/^[A-Za-z0-9_-]{1,80}$/.test(projectId)) return { ok: false, error: '无效的字幕项目 ID' };
      const pf = path.join(PROJECTS_DIR, `${projectId}.json`);
      if (!fs.existsSync(pf)) return { ok: false, error: '找不到当前字幕项目' };
      if (!videoPath || !fs.existsSync(videoPath)) return { ok: false, error: '找不到选择的视频文件' };
      if (!VIDEO_EXTS.has(extOf(videoPath))) return { ok: false, error: '不支持这个视频格式' };
      let vst; try { vst = fs.statSync(videoPath); } catch { vst = null; }
      if (!vst || !vst.isFile()) return { ok: false, error: '选择的视频文件无效' };
      const info = await probeFile(videoPath);
      if (!info || info.probeError || !info.width || !info.height) return { ok: false, error: '无法读取视频信息，请确认视频文件完整且格式受支持' };
      const project = JSON.parse(await fsp.readFile(pf, 'utf8'));
      const maxCueEnd = (project.cues || []).reduce((m, c) => Math.max(m, Number(c.end) || 0), 0);
      project.videoPath = videoPath;
      project.videoName = path.basename(videoPath);
      project.width = Number(info.width) || project.width || 1920;
      project.height = Number(info.height) || project.height || 1080;
      project.fps = Number(info.fps) || 0;
      project.duration = Math.max(Number(info.duration) || 0, maxCueEnd + 0.5, 1);
      if (String(project.presetName || '').startsWith('导入字幕')) project.presetName = '导入字幕 + 视频';
      project.preview = { path: null, ready: false };
      project.importedSubtitle = { ...(project.importedSubtitle || {}), hasVideo: true, videoPath, attachedAt: new Date().toISOString() };
      project.updatedAt = new Date().toISOString();
      // 如果之前缓存过旧预览代理（或空项目遗留），先删除以确保为新关联的视频重新生成预览
      try { const oldPreview = path.join(WORK_DIR, projectId, 'preview.mp4'); if (fs.existsSync(oldPreview)) fs.unlinkSync(oldPreview); } catch { /* ignore */ }
      const tmp = pf + '.tmp-' + process.pid;
      await fsp.writeFile(tmp, JSON.stringify(project), 'utf8');
      await fsp.rename(tmp, pf);
      return { ok: true, projectId, project, width: project.width, height: project.height, duration: project.duration };
    } catch (err) {
      return { ok: false, error: String(err && err.message || err) };
    }
  });

  ipcMain.handle('project:list', async () => {
    const out = [];
    let entries = [];
    try { entries = await fsp.readdir(PROJECTS_DIR, { withFileTypes: true }); } catch { return out; }
    for (const ent of entries) {
      if (!ent.isFile() || !ent.name.toLowerCase().endsWith('.json')) continue;
      const fp = path.join(PROJECTS_DIR, ent.name);
      try {
        const raw = await fsp.readFile(fp, 'utf8');
        const p = JSON.parse(raw);
        if (!p || !Array.isArray(p.cues) || !/^[A-Za-z0-9_-]{1,80}$/.test(String(p.id || ''))) continue;
        const cues = p.cues;
        let issueCount = 0;
        for (const c of cues) {
          const fl = Array.isArray(c && c.flags) ? c.flags : [];
          if (fl.includes('untranslated') || fl.includes('check') || fl.includes('asr_error')) issueCount++;
        }
        const st = await fsp.stat(fp).catch(() => null);
        const updatedAt = p.updatedAt || (st && st.mtime ? st.mtime.toISOString() : new Date().toISOString());
        const hasVideo = !!p.videoPath;
        out.push({
          id: String(p.id), title: p.title || p.videoName || '未命名字幕项目', videoName: p.videoName || '',
          presetName: p.presetName || '', cueCount: cues.length, width: Number(p.width) || 0, height: Number(p.height) || 0,
          duration: Number(p.duration) || 0, updatedAt, createdAt: p.createdAt || updatedAt,
          videoPath: p.videoPath || '', hasVideo, videoExists: hasVideo ? fs.existsSync(p.videoPath) : false, imported: !!p.importedSubtitle, issueCount,
        });
      } catch { /* 跳过损坏或非项目 JSON */ }
    }
    out.sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)));
    return out;
  });
  ipcMain.handle('project:discard', async (_e, projectId) => {
    const id = String(projectId || '');
    if (!/^[A-Za-z0-9_-]{1,80}$/.test(id)) return { ok: false, error: '无效的项目 ID' };
    let removedProject = false;
    try { await fsp.unlink(path.join(PROJECTS_DIR, `${id}.json`)); removedProject = true; } catch { /* 可能已不存在 */ }
    // 删除与当前项目相关的缓存：工作目录（预览/ASR/MT/polish等）与独立预览缓存
    for (const dir of [path.join(WORK_DIR, id), path.join(DATA_DIR, 'previews', id)]) {
      try { await fsp.rm(dir, { recursive: true, force: true, maxRetries: 3, retryDelay: 120 }); } catch { /* ignore */ }
    }
    // 清理该项目遗留的任务配置/日志缓存（不影响已导出到视频目录的字幕文件与原视频）
    try {
      const jobEntries = await fsp.readdir(JOBS_DIR).catch(() => []);
      for (const name of jobEntries) if (name.startsWith(id + '-') && name.endsWith('.json')) { try { await fsp.unlink(path.join(JOBS_DIR, name)); } catch { /* ignore */ } }
      const logEntries = await fsp.readdir(LOGS_DIR).catch(() => []);
      for (const name of logEntries) if (name.startsWith('job-' + id + '-') && name.endsWith('.log')) { try { await fsp.unlink(path.join(LOGS_DIR, name)); } catch { /* ignore */ } }
    } catch { /* ignore */ }
    try { previewJobs.delete(id); } catch { /* ignore */ }
    try { freshRestartProjects.delete(id); } catch { /* ignore */ }
    return { ok: true, projectId: id, removedProject };
  });

  ipcMain.handle('project:load', async (_e, projectId) => {
    if (!/^[A-Za-z0-9_-]{1,80}$/.test(String(projectId))) return null;
    try {
      const text = await fsp.readFile(path.join(PROJECTS_DIR, `${projectId}.json`), 'utf8');
      return JSON.parse(text);
    } catch { return null; }
  });
  ipcMain.handle('project:save', async (_e, project) => {
    if (!project || !/^[A-Za-z0-9_-]{1,80}$/.test(String(project.id || ''))) throw new Error('无效的项目 ID');
    const data = JSON.stringify({ ...project, updatedAt: new Date().toISOString() });
    if (data.length > 80 * 1024 * 1024) throw new Error('项目数据过大');
    const dest = path.join(PROJECTS_DIR, `${project.id}.json`);
    const tmp = `${dest}.tmp-${process.pid}`;
    await fsp.writeFile(tmp, data, 'utf8');
    await fsp.rename(tmp, dest);
    return { ok: true, updatedAt: project.updatedAt || null };
  });
  ipcMain.handle('project:export', async (_e, payload) => {
    const projectId = String(payload && payload.projectId || '');
    if (!/^[A-Za-z0-9_-]{1,80}$/.test(projectId)) throw new Error('无效的项目 ID');
    const formats = Array.isArray(payload.formats) && payload.formats.length ? payload.formats : ['ass'];
    // 字幕导出文件优先放在字幕项目对应的原视频所在文件夹；读不到项目时退回软件目录 output/
    let targetDir = OUTPUT_DIR;
    try {
      const project = JSON.parse(await fsp.readFile(path.join(PROJECTS_DIR, `${projectId}.json`), 'utf8'));
      targetDir = outputDirForVideo(project.videoPath);
    } catch { /* fallback */ }
    return await runExport(projectId, formats, targetDir);
  });
  ipcMain.handle('project:relayout', async (_e, payload) => {
    const projectId = String(payload && payload.projectId || '');
    if (!/^[A-Za-z0-9_-]{1,80}$/.test(projectId)) throw new Error('无效的项目 ID');
    return await runRelayout(projectId, payload && payload.lineMode);
  });

  /** 清除某个视频已生成的字幕：删除字幕工程、断点缓存/预览代理，并删除登记过的 .ass/.srt 导出文件。原视频永不被触碰。 */
  ipcMain.handle('project:clear', async (_e, payload) => {
    const projectId = String(payload && payload.projectId || '');
    if (!/^[A-Za-z0-9_-]{1,80}$/.test(projectId)) throw new Error('无效的项目 ID');
    const pf = path.join(PROJECTS_DIR, `${projectId}.json`);
    let project = null;
    try { project = JSON.parse(await fsp.readFile(pf, 'utf8')); } catch { project = null; }
    const files = new Set();
    for (const out of (Array.isArray(payload && payload.outputs) ? payload.outputs : [])) {
      if (typeof out === 'string' && out) files.add(out);
    }
    for (const item of (project && Array.isArray(project.exports) ? project.exports : [])) {
      if (item && typeof item.path === 'string' && item.path) files.add(item.path);
    }
    let removedFiles = 0;
    for (const p of files) {
      // 只允许清理字幕文件，绝不删除视频或其它文件
      if (!['.ass', '.srt'].includes(path.extname(p).toLowerCase())) continue;
      try { const st = await fsp.stat(p); if (st.isFile()) { await fsp.unlink(p); removedFiles++; } } catch { /* 已不存在 */ }
    }
    try { await fsp.unlink(pf); } catch { /* ignore */ }
    try { await fsp.rm(path.join(DATA_DIR, 'work', projectId), { recursive: true, force: true }); } catch { /* ignore */ }
    try { await fsp.rm(path.join(DATA_DIR, 'previews', projectId), { recursive: true, force: true }); } catch { /* ignore */ }
    return { ok: true, removedFiles };
  });

  /** 只删除登记过的 .ass/.srt 字幕输出文件（用于预设变更清理旧产物，不触碰视频等其它文件）。 */
  ipcMain.handle('files:deleteSubtitleOutputs', async (_e, paths) => {
    let removed = 0;
    for (const p of (Array.isArray(paths) ? paths : [])) {
      if (typeof p !== 'string' || !p) continue;
      if (!['.ass', '.srt'].includes(path.extname(p).toLowerCase())) continue;
      try { const st = await fsp.stat(p); if (st.isFile()) { await fsp.unlink(p); removed++; } } catch { /* 已不存在或无法删除 */ }
    }
    return { ok: true, removed };
  });

  /* ---- 字幕字体库 ---- */
  ipcMain.handle('fonts:list', async () => await listFontCatalog());
  ipcMain.handle('fonts:import', async (e, paths) => {
    let files = Array.isArray(paths) ? paths : null;
    if (!files) {
      const w = senderWindow(e);
      const res = await dialog.showOpenDialog(w, {
        title: '安装自定义字体', properties: ['openFile', 'multiSelections'],
        filters: [{ name: '字体文件（TTF / OTF / TTC）', extensions: ['ttf', 'otf', 'ttc'] }],
      });
      if (res.canceled) return { added: [], errors: [], canceled: true };
      files = res.filePaths;
    }
    return await importFontFiles(files);
  });
  ipcMain.handle('fonts:read', async (_e, id) => {
    const fonts = await listFontCatalog();
    const f = fonts.find(x => x.id === id);
    if (!f || !f.filePath || f.system) return null;
    try {
      const st = await fsp.stat(f.filePath);
      if (st.size > 80 * 1024 * 1024) return null;
      return await fsp.readFile(f.filePath);
    } catch { return null; }
  });
  ipcMain.handle('fonts:remove', async (_e, id) => {
    if (typeof id !== 'string' || !id.startsWith('user:')) return { ok: false, error: '内置/系统字体不可移除' };
    const name = id.slice(5);
    if (!name || name.includes('/') || name.includes('\\') || name.includes('..')) return { ok: false, error: '无效字体标识' };
    const full = path.resolve(USER_FONTS_DIR, name);
    if (path.dirname(full).toLowerCase() !== path.resolve(USER_FONTS_DIR).toLowerCase()) return { ok: false, error: '无效字体路径' };
    try { await fsp.unlink(full); return { ok: true }; } catch (err) { return { ok: false, error: err.message }; }
  });
  ipcMain.handle('fonts:openFolder', async () => openFolderSafe(USER_FONTS_DIR, { create: true }));
  ipcMain.handle('fonts:openBuiltinFolder', async () => openFolderSafe(FONTS_ASSET_DIR, { create: false }));

  ipcMain.handle('preview:ensure', async (_e, payload) => {
    const projectId = String(payload && payload.projectId || '');
    const videoPath = String(payload && payload.videoPath || '');
    return await ensurePreview(projectId, videoPath);
  });

  if (process.env.CJ_TEST === '1') {
    ipcMain.handle('test:setSize', (e, w, h) => {
      const win = senderWindow(e); if (!win) return false;
      win.unmaximize();
      win.setSize(Math.round(w), Math.round(h));
      return true;
    });
    ipcMain.handle('test:maximize', e => { const w = senderWindow(e); if (!w) return false; if (w.isMaximized()) w.unmaximize(); else w.maximize(); return true; });
  }
}

const gotLock = process.env.CJ_ALLOW_MULTI === '1' ? true : app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) { if (mainWindow.isMinimized()) mainWindow.restore(); mainWindow.show(); mainWindow.focus(); }
  });
  app.whenReady().then(() => {
    setupIpc();
    createWindow();
    app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
  });
  app.on('before-quit', () => { killCurrentJob(); cleanupCacheOnExit(); });
  app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
}
