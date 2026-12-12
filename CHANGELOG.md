# Changelog

All notable changes are listed here, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Version numbers

Every add-on in this repository has its own version and uses
[Semantic Versioning](https://semver.org/): **MAJOR.MINOR.PATCH**, for example `0.1.0`.

| Part  | Raised when ...                                             | Example        |
|-------|-------------------------------------------------------------|----------------|
| MAJOR | something changes in a way that breaks existing use         | 0.4.1 -> 1.0.0 |
| MINOR | a feature is added, existing behaviour keeps working        | 0.4.1 -> 0.5.0 |
| PATCH | only bugs are fixed, nothing new                            | 0.4.0 -> 0.4.1 |

- Raising a part resets the parts to its right to 0.
- **0.y.z** means the add-on is still in development; a MINOR release may still change things.
- The version of an add-on is set once, in the `version` attribute of its `addons/<id>/addon.xml`
  (Kodi updates an add-on only if that number is higher than the installed one).
- Releases are tagged in Git as `<addon-id>/vMAJOR.MINOR.PATCH`, for example
  `plugin.program.artlibcleanup/v0.1.0`.
- Changes not yet released are collected under `[Unreleased]`. Entries name the add-on.

## [Unreleased]
### Added
- `service.downloadtolocal` 0.1.0 (new, not released yet): downloads movies, episodes, seasons
  and shows from the NAS to a folder on the device from the context menu (submenu
  *DownloadToLocal*). Playback uses the local copy instead of the network file (also when the NAS
  cannot be reached) and writes the watch state to the library item. Local copies get a LOCAL
  badge on their poster or thumbnail (Pillow if available, else built-in PNG/JPEG decoders).
  Watch folders on the NAS are checked regularly and new files are downloaded automatically.

### Fixed
- `service.watchsync` 0.3.1 to 0.3.3 (test builds): a device could not take over the state of files that another
  device plays from a location it cannot translate (e.g. a tablet's local `/storage/...` path seen by
  a phone that only plays from the NAS): nothing was written and the entry was never tried again.
  Files seen in a shown folder now teach the path (one per location), and entries without a
  local path are tried again after that. A device's own local path (e.g. `/storage/1234-5678/...`)
  is its own location now, so it resolves to itself and no longer triggers learning and retries
  at every sync.
  A library item is also written for the path of the file view: Kodi keeps the resume data of a
  file per path, so the local copy in the library and the same file played from the share are
  separate entries; only the library one was written, so the share showed no resume point.

### Changed
- `repository.rarkh` 1.0.3 (not released yet), `repository.rarkh.test`: new icon (Rarkh Repo logo).
- `plugin.program.artlibcleanup` 0.1.5 and `service.watchsync` 0.3.4 (not released yet): new icons.
- Fanart images removed from all add-ons (files, `<fanart>` entries, build and README).
- Test channel (`tools/build_repo.py --channel test`): every package is marked as a test. The version
  gets `-rcN` (counting up per build of the same number, e.g. `0.3.4-rc1`), the name `(Test)`, the
  icon a red diagonal TEST stamp (Pillow; an add-on without an icon gets one made from its name). The sources in
  `addons/` stay unchanged.

### Added
- `repository.rarkh.test` 1.0.0: repository add-on of a test channel (branch `dev`, folder
  `repo-test/`). `tools/build_repo.py --channel test --only <id>` builds it with just the named
  add-ons, so no add-on id is offered by both channels; the release channel leaves it out.

### Changed
- `tools/build_repo.py`: the MD5 checksum is marked as not security-relevant (Kodi needs MD5).

## [service.resolutiontagger 0.2.0]
### Added
- Video plugin with a "continue watching" widget for TV shows
  (`plugin://service.resolutiontagger/?action=continue&filter=4k|hd|all&limit=25`), filtered by
  the resolution tags. Per show one episode: a started episode first, else the next one after the
  last watched; specials and gaps by setting; real library items (context menu, resume); JSON-RPC
  batches and a 30 s cache. The root lists the three widgets as folders for the widget dialog of a
  skin.
- Setting *Episode thumb as fanart* (on): skins that offer only Poster/FanArt for add-on widgets
  (Aeon Nox) show episode thumbnails with the widget art FanArt.

### Changed
- The plugin is the first extension point, so Kodi lists the add-on under video add-ons (Skin
  Shortcuts asks Kodi only by the main type); the tagging service runs as before.

## [service.resolutiontagger 0.1.0]
### Added
- First release. Tags every TV show in the video library with 4K, HD or SD by the real video
  resolution of its episodes (stream details; cinemascope is judged by its width), so smart
  playlists can filter by tag. Runs after library scans and clean-ups, at startup and on request;
  mixed shows by majority, both tags or the highest resolution; foreign tags are kept and only
  changed shows are written.

## [service.watchsync 0.3.3]
### Fixed
- A device could not take over the state of files that another device plays from a location it
  cannot translate (e.g. a tablet's local `/storage/...` path seen by a phone that only plays from
  the NAS): nothing was written and the entry was never tried again. Files seen in a shown folder
  now teach the path (one per location), and entries without a local path are tried again.
- A device's own local path (e.g. `/storage/1234-5678/...`) is its own location now, so it resolves
  to itself and no longer triggers learning and retries at every sync.
- A library item is also written for the path of the file view: Kodi keeps the resume data of a
  file per path, so the local copy in the library and the same file played from the share are
  separate entries; only the library one was written, so the share showed no resume point.

## [service.watchsync 0.3.0]
### Added
- First release. Keeps watch status (watched/unwatched, resume point) in sync between several Kodi
  installations through small files on a NAS. Only the Kodi API and the Python standard library;
  nothing runs on the NAS.
- Storage as immutable event files and per-device snapshots (written via `xbmcvfs` as tmp + rename,
  no locking), merged by the newest UTC timestamp; offline queue, local cache, each device cleans up
  only its own events.
- Media are recognised automatically across devices (by fingerprint, otherwise by file name and
  last folders; protocol, host, share, drive and letter case do not matter). Path mappings are
  optional.
- The synced state is written to Kodi's database (library items and files outside the library), so
  Kodi's own "resume from ..." dialog asks where to continue. The add-on never jumps to a position
  and never asks by itself.
- Marks set by hand are sent: library items through Kodi's notification, files outside the
  library by looking at the folder shown in the file view when a mark was set (also whole
  folders). Stopping within 1 s of the start clears a saved position on all devices.
- Program menu and settings: sync now, status, path mappings, log, rebuild cache, connection test
  (writes in every folder), write test, check for updates (shows installed and offered version).
- Made for big libraries: incremental merge, only changed entries go to Kodi, split cache.
  Measured with 10,000 media: a sync round without news takes well under a millisecond.
- English and German texts, README with architecture, settings and a two-device test guide.
- NAS permissions: all devices must be allowed to write into the sub folders (see the README).

## [plugin.program.artlibcleanup 0.1.4]
### Changed
- Internal refactoring for SonarQube (smaller functions, shared constants, one constant for the
  `Textures.GetTextures` method name), no change in behaviour.

## [plugin.program.artlibcleanup 0.1.3]
### Fixed
- Sizes showed as 0 KB: the `size` in the texture database is a size class, not bytes. The size is now read from the cached file (`special://thumbnails/`).

## [repository.rarkh 1.0.2]
### Changed
- New icon, cut from the fanart (the old one was a placeholder).

## [repository.rarkh 1.0.1]
### Changed
- New fanart image.

## [plugin.program.artlibcleanup 0.1.2]
### Changed
- New fanart image.
- Test suite covers 100 % of the add-on code and `tools/` (lines and branches); the pipeline fails
  below 100 %.

## [plugin.program.artlibcleanup 0.1.1]
### Fixed
- `Textures.GetTextures` failed with "Invalid params": the image cache is now read in one call without `limits`.
### Added
- Repository layout: `addons/` (sources), `repo/` (generated), `tools/build_repo.py`, VS Code
  build task.
- `repository.rarkh` 1.0.0: repository add-on that serves `repo/` from GitHub (raw).
- `plugin.program.artlibcleanup` 0.1.0: finds and removes cached images (fanart, screenshots,
  actor thumbnails) of items that are no longer in the video or music library. Preview (dry run)
  by default; German and English texts.

### Changed
- `service.watchsync` moved from the repository root to `addons/` (version unchanged, 0.1.0).

### Removed
- `repository.meinrepo` (GitHub Pages), the old `build.py` and `zips/`, replaced by the layout above.
