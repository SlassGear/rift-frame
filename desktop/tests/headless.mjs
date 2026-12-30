// Runs the Electron e2e suite without showing windows on the developer's desktop.
// On Linux the suite always runs inside Xvfb; Electron is forced to X11 there (see launch() in the spec),
// otherwise a Wayland session would put the windows on the real screen.
import { execFileSync, spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';

const cli = createRequire(import.meta.url).resolve('@playwright/test/cli');
const args = [cli, 'test', ...process.argv.slice(2)];
const env = {...process.env};
delete env.WAYLAND_DISPLAY;

// Found with the real home: version managers look for their settings there.
if (!env.RIFT_FRAME_PYTHON) {
  const windows = process.platform === 'win32';
  const local = path.resolve('..', '.venv', windows ? 'Scripts/python.exe' : 'bin/python');
  if (existsSync(local)) env.RIFT_FRAME_PYTHON = local;
  else {
    try {
      env.RIFT_FRAME_PYTHON = execFileSync(windows ? 'python' : 'python3', ['-c', 'import sys; print(sys.executable)'], {encoding: 'utf8'}).trim();
    } catch { /* The tests of an installed app may bring theirs. */ }
  }
}
// The models and settings that all SG tools share must not be this computer's own.
let home;
if (!env.RIFT_FRAME_TEST_HOME) {
  home = mkdtempSync(path.join(tmpdir(), 'rift-frame-e2e-'));
  Object.assign(env, {RIFT_FRAME_TEST_HOME: home, HOME: home, USERPROFILE: home, SLASSGEAR_HOME: path.join(home, 'slassgear')});
  if (process.platform === 'win32') {
    // Windows derives these folders from USERPROFILE and never makes them; without them Electron ends in an error dialog.
    Object.assign(env, {APPDATA: path.join(home, 'AppData', 'Roaming'), LOCALAPPDATA: path.join(home, 'AppData', 'Local')});
    for (const folder of [env.APPDATA, env.LOCALAPPDATA]) mkdirSync(folder, {recursive: true});
  }
}

let result;
if (process.platform === 'linux' && !process.env.RIFT_FRAME_TEST_XVFB) {
  if (spawnSync('xvfb-run', ['--help'], {stdio: 'ignore'}).error) {
    console.error('Install xvfb-run (xorg-x11-server-Xvfb) so the desktop tests stay headless.');
    process.exit(2);
  }
  result = spawnSync('xvfb-run', ['-a', '-s', '-screen 0 1600x1000x24', process.execPath, ...args],
    {stdio: 'inherit', env: {...env, RIFT_FRAME_TEST_XVFB: '1'}});
} else {
  result = spawnSync(process.execPath, args, {stdio: 'inherit', env});
}
if (home) rmSync(home, {recursive: true, force: true, maxRetries: 5});
process.exit(result.status ?? 1);
