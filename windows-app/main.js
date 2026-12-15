const { app, BrowserWindow, session, shell } = require("electron");
const path = require("path");

const APP_URL = "https://ips-vehicle-tracking-staging.onrender.com/";

function isOurWebsite(value) {
  try {
    return new URL(value).origin === "https://ips-vehicle-tracking-staging.onrender.com";
  } catch {
    return false;
  }
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1000,
    minHeight: 700,
    show: false,
    autoHideMenuBar: true,
    title: "IPS Vehicle Tracking",
    icon: path.join(__dirname, "assets", "ips-512.png"),
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true
    }
  });

  win.once("ready-to-show", () => win.show());

  win.webContents.setWindowOpenHandler(({ url }) => {
    if (!isOurWebsite(url)) shell.openExternal(url);
    return { action: "deny" };
  });

  win.webContents.on("will-navigate", (event, url) => {
    if (!isOurWebsite(url)) {
      event.preventDefault();
      shell.openExternal(url);
    }
  });

  win.loadURL(APP_URL);
}

app.whenReady().then(() => {
  const ses = session.defaultSession;

  ses.setPermissionRequestHandler((webContents, permission, callback) => {
    const allowed = permission === "media" &&
      isOurWebsite(webContents.getURL());
    callback(allowed);
  });

  ses.setPermissionCheckHandler((webContents, permission, requestingOrigin) => {
    return permission === "media" &&
      isOurWebsite(requestingOrigin || webContents.getURL());
  });

  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});
