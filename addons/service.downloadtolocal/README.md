# DownloadToLocal

Kodi add-on (Kodi 19 and newer) that copies movies and episodes from a NAS share to the device
(phone, tablet, PC), so they play without the network. Only the Kodi Python API and the Python
standard library are used; Pillow (`script.module.pil`) is used for the badge if Kodi offers it.

- **Context menu** (right click / long press) on a movie, episode, season or show in the library,
  or on a video file on an `smb://`/`nfs://` share: submenu *DownloadToLocal* with
  *Download*, *Delete local copy* and, on shows and seasons, *Download new episodes
  automatically*.
- **Download folder** in the settings (default: the add-on's folder in the Kodi profile). It must
  be a folder on the device. The copy keeps the folders below the video source, e.g.
  `smb://nas/Media/Serien/Show/S01/E01.mkv` becomes `<download folder>/Serien/Show/S01/E01.mkv`.
  Subtitles next to the video (`.srt`, `.ass`, `.sub`/`.idx`, ...) are copied along.
- **Playback**: when a network file with a local copy starts, the local copy is played from the
  same position (a short flicker at the start). If the NAS cannot be reached, Kodi reports the
  failed playback and the add-on then plays the local copy of the focused item (asking where to
  resume). Kodi does not know the local file as a library item, so the add-on writes the watch
  state (watched, resume point) of a local playback to the library item.
- **Badge**: a local copy gets a green *LOCAL* marker on its poster (movies) or thumbnail
  (episodes). The add-on makes a copy of the image with the badge and sets it as the item's
  artwork; deleting the local copy (or switching the badge off) puts the original back. After a
  library refresh replaced the artwork, the badge is set again (at the next check: at the start,
  after a library scan, then hourly).
- **Watch folders** (settings → *Manage watch folders*, or the context menu on a show): folders on
  the NAS that are checked regularly (default every 15 minutes). The first check only notes what
  is there (on adding a folder the add-on asks whether to download the existing files now). A new
  file is downloaded once its size did not change between two checks one minute apart (it may
  still be copied to the NAS).

## How it works

```
service.py              background service: settings, player callbacks, worker thread
default.py              program menu / RunScript actions of the settings dialog
context_*.py            the three context menu entries
downloadtolocal/
  worker.py             queue, downloads, badges, watch folders (the only writer of the index)
  copier.py             share -> device, as <name>.part, resumes where it stopped
  player.py             plays the local copy instead of the network file
  library.py            JSON-RPC: files of an item, artwork, watch state, sources
  watch.py              new files in watch folders
  badge.py, jpeg.py, png.py   the badge; pure-Python PNG/JPEG decoders if there is no Pillow
  store.py, inbox.py    index.json and requests (small JSON files in requests/)
```

The context menu and the menu never change the index themselves: they write a request file to
`<profile>/requests/` and wake the service with `NotifyAll`. The worker runs in its own thread, so
a long download never blocks the player callbacks. A running download looks for new requests
every 2 seconds; it pauses (and goes on later from where it stopped) for a request, while a video
plays from the network (setting), and when Kodi shuts down. A share that cannot be reached is
tried again after 5 minutes.

Data in the add-on profile (`special://profile/addon_data/service.downloadtolocal/`):
`index.json` (copies and queue), `watch.json` (files seen in the watch folders), `status.json`
(current download, for the menu), `badges/` (the badge images), `requests/`.

## Limits

- The pure-Python JPEG decoder reads baseline JPEGs (what Kodi writes to its texture cache);
  progressive JPEGs need Pillow, otherwise the item keeps its normal artwork (logged).
- The badge is only set on movies and episodes, not on seasons and shows.
- Multi-part movies (`stack://`) and files inside archives are not downloaded.
- Kodi's own "Playback failed" message still appears when the NAS cannot be reached; the local
  copy starts right after it.
