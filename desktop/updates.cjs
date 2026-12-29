// Updates of the app itself, through the signed record that kakunouko checks. While update.json names no record and no
// key this is off, and the app only tells that slassgear.com has a newer version (update.check of the worker).
const {readFileSync} = require('node:fs');
const {app} = require('electron');

function settings() {
  // Only a checkout may take other addresses and keys, for its tests.
  const other = !app.isPackaged && process.env.RIFT_FRAME_UPDATE_CONFIG;
  return other ? JSON.parse(readFileSync(other, 'utf8')) : require('./update.json');
}

/** `kitCall` asks the worker's kakunouko; `busy` and `shutdown` are those of createUpdater. Null while updates are off. */
function appUpdates({kitCall, busy, shutdown, changed}) {
  const {records, downloads, keys} = settings();
  if (!records.length || !Object.keys(keys).length) return null;
  const {createUpdater} = require('./dist/libkakunouko-electron.cjs');
  // The worker holds the only connection to kakunouko, and ends it when it stops.
  const kit = {info: {app: 'rift-frame'}, call: kitCall, close: async () => {}};
  const updater = createUpdater({kit, channel: 'site', releaseUrls: records, keys, downloadBases: downloads, busy, shutdown});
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
    prepareGoBack: () => updater.prepareGoBack(),
  };
}

module.exports = {appUpdates};
