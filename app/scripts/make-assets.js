// 一次性资源生成：用 Electron 离屏 Canvas 渲染壁纸与软件图标
// 运行: electron scripts/make-assets.js
const { app, BrowserWindow } = require('electron');
const path = require('path');
const fs = require('fs');

const ROOT = path.resolve(__dirname, '..');
const OUT = path.join(ROOT, 'renderer', 'assets');
const WALL_DIR = path.join(OUT, 'wallpapers');
const WALLS = ['qinglan', 'yanxia', 'liusha', 'zhulu', 'daishan'];

function saveDataUrl(dataUrl, dest) {
  const m = /^data:([^;]+);base64,(.*)$/.exec(dataUrl);
  if (!m) throw new Error('unexpected data url');
  fs.writeFileSync(dest, Buffer.from(m[2], 'base64'));
  return Buffer.from(m[2], 'base64').length;
}

app.disableHardwareAcceleration();
app.whenReady().then(async () => {
  fs.mkdirSync(WALL_DIR, { recursive: true });
  const win = new BrowserWindow({
    show: false, width: 1024, height: 768, useContentSize: true,
    webPreferences: { offscreen: true, backgroundThrottling: false },
  });
  await win.loadFile(path.join(__dirname, 'asset-painter.html'));
  for (let i = 0; i < 100; i++) {
    const ok = await win.webContents.executeJavaScript('!!window.__assetReady');
    if (ok) break;
    await new Promise(r => setTimeout(r, 80));
  }
  for (const id of WALLS) {
    const dataUrl = await win.webContents.executeJavaScript(`window.paintAsset(${JSON.stringify(id)}, 2560, 1440)`);
    const bytes = saveDataUrl(dataUrl, path.join(WALL_DIR, `${id}.jpg`));
    console.log(`wallpaper ${id}: ${(bytes / 1024).toFixed(0)} KB`);
  }
  const iconPng = await win.webContents.executeJavaScript('window.paintAsset("icon", 512, 512)');
  saveDataUrl(iconPng, path.join(OUT, 'icon.png'));
  console.log('icon saved');
  win.destroy();
  app.quit();
}).catch(err => { console.error(err); app.exit(1); });
