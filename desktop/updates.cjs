// Updates of the app itself, through the release record of slassgear.com. kakunouko reads it, and only a file with the
// SHA-512 in it is installed. With no record named this is off, and the app only tells that slassgear.com has a newer
// version (update.check of the worker).
const {constants, copyFileSync, existsSync, linkSync, readFileSync, renameSync, rmSync} = require('node:fs');
const {app, autoUpdater} = require('electron');

function settings() {
  const other = process.env.RIFT_FRAME_UPDATE_CONFIG;
  if (!other) return require('./update.json');
  // For the tests. What an installed app replaces itself with must not depend on its surroundings, so there it only
  // turns updates off: a test run never reaches the website, nor installs a release over the version under test.
  return app.isPackaged ? {records: []} : JSON.parse(readFileSync(other, 'utf8'));
}

/**
 * electron-updater deletes the AppImage before it moves the new one there, so a full or lost disk would leave none.
 * Until it has started the new one, the old one has a second name beside it. Returns what puts it back.
 */
function keepProgram(program) {
  if (!program) return () => {};
  let second = `${program}.before-update`;
  // A file of that name may be the user's, or the only program left by an update that lost its power.
  for (let number = 2; existsSync(second); number++) second = `${program}.before-update-${number}`;
  try {
    try {linkSync(program, second);} catch {copyFileSync(program, second, constants.COPYFILE_EXCL);}
  } catch (error) {
    // In a folder that takes no new file, the old one cannot be deleted either. Otherwise better no update.
    if (['EACCES', 'EROFS'].includes(error.code)) return () => {};
    throw error;
  }
  let kept = true;
  const end = restore => {
    if (!kept) return;
    kept = false;
    try {
      if (restore) renameSync(second, program);
      rmSync(second, {force: true}); // Two names of the same file are both still there after the rename.
    } catch (error) {
      console.error('The program before the update is still at', second, error.code);
    }
  };
  autoUpdater.once('before-quit-for-update', () => end(false));
  app.once('quit', () => end(true));
  return () => end(true);
}

/** `kitCall` asks the worker's kakunouko; `busy` and `shutdown` are those of createUpdater. Null while updates are off. */
function appUpdates({kitCall, busy, shutdown, changed}) {
  const {records} = settings();
  if (!records.length) return null;
  const {createUpdater} = require('./dist/libkakunouko-electron.cjs');
  // The worker holds the only connection to kakunouko, and ends it when it stops.
  const kit = {info: {app: 'rift-frame'}, call: kitCall, close: async () => {}};
  let putBack = () => {};
  const updater = createUpdater({kit, channel: 'site', releaseUrls: records, busy, shutdown: async () => {
    await shutdown();
    putBack = keepProgram(process.platform === 'linux' && process.env.APPIMAGE);
  }});
  updater.onChange(changed);
  const still = new Set(['idle', 'latest', 'available', 'failed']);
  return {
    async get() {
      const previous = still.has(updater.state.state) ? await updater.previous().catch(() => null) : null;
      return {state: updater.state, notices: updater.notices, previous};
    },
    check: maxAgeSeconds => updater.check({maxAgeSeconds}),
    download: () => updater.download(),
    cancel: () => updater.cancel(),
    installAndRestart: () => updater.installAndRestart(),
    /** After an installation that did not start. */
    putBack: () => putBack(),
    prepareGoBack: () => updater.prepareGoBack(),
  };
}

module.exports = {appUpdates, keepProgram};
