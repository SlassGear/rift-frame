// Updates of the app itself, through the release record of slassgear.com. kakunouko reads it, and only a file with the
// SHA-512 in it is installed. With no record named this is off, and the app only tells that slassgear.com has a newer
// version (update.check of the worker).
const {readFileSync} = require('node:fs');
const {app} = require('electron');

function settings() {
  const other = process.env.RIFT_FRAME_UPDATE_CONFIG;
  if (!other) return require('./update.json');
  // For the tests. What an installed app replaces itself with must not depend on its surroundings, so there it only
  // turns updates off: a test run never reaches the website, nor installs a release over the version under test.
  return app.isPackaged ? {records: []} : JSON.parse(readFileSync(other, 'utf8'));
}

/** `kitCall` asks the worker's kakunouko; `busy` and `shutdown` are those of createUpdater. Null while updates are off. */
function appUpdates({kitCall, busy, shutdown, changed}) {
  const {records} = settings();
  if (!records.length) return null;
  const {createUpdater} = require('./dist/libkakunouko-electron.cjs');
  // The worker holds the only connection to kakunouko, and ends it when it stops.
  const kit = {info: {app: 'rift-frame'}, call: kitCall, close: async () => {}};
  const updater = createUpdater({kit, channel: 'site', releaseUrls: records, busy, shutdown});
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
