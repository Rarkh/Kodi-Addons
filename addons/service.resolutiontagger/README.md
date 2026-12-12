# ResolutionTagger

Kodi 20+ add-on (Python 3, also on Fire TV) that tags every TV show in the video library with
**4K**, **HD** or **SD** by the real video resolution of its episodes. Smart playlists can then
filter shows by tag, no matter in which folder or on which drive they are. A video plugin adds a
**continue watching** widget for TV shows that filters by the same tags.

## How it works

1. The service starts with Kodi and runs after every library scan
   (`VideoLibrary.OnScanFinished`), every clean-up (`VideoLibrary.OnCleanFinished`), once at
   startup (setting, default on, 60 s after the start) and on request (*Check all shows now*).
2. It reads all shows (`VideoLibrary.GetTVShows`, with their tags) and per show its episodes
   (`VideoLibrary.GetEpisodes`, with `streamdetails`).
3. Every episode is classified by the first video stream:

   | Class | Rule (default)                       | Examples                                  |
   |-------|--------------------------------------|-------------------------------------------|
   | 4K    | width >= 3200 or height >= 2000      | 3840x2160, 3840x1600, 4096x1716           |
   | HD    | width >= 1200 or height >= 720       | 1920x1080, 1920x800, 1280x720, 1280x536   |
   | SD    | everything below                     | 720x576, 1024x576, 720x480                |

   The width counts too, so cinemascope material (letterboxed, height cut) lands in the right
   class. Episodes without stream details (not scanned yet, stream details off) are skipped.
4. The show gets its tag(s) by the setting *Shows with mixed resolutions*:
   - **Majority of episodes** (default): the most frequent class; a tie goes to the higher one.
   - **Both tags**: one tag per class that occurs.
   - **Highest resolution**: the highest class that occurs.
5. Only the add-on's own tags are replaced; all other tags of a show stay. A show is written
   (`VideoLibrary.SetTVShowDetails`) only when its tags really change. A show where no episode
   has stream details keeps its tags; this is logged.

Renaming the tags in the settings works: the old names are remembered and removed from the
shows at the next run, then forgotten once a run went through without errors.

The run pauses briefly between two shows and stops at once when Kodi shuts down, so libraries
with thousands of shows (also a shared MySQL library) do not slow Kodi down. Errors of single
shows are logged and the run goes on; if the library cannot be read at all, nothing is changed.

## Install

Through the Rarkh repository (see the main README), or from a ZIP:
*Settings → Add-ons → Install from zip file*, pick `service.resolutiontagger-<version>.zip`
(allow "Unknown sources" if asked). On a Fire TV, put the ZIP on a share Kodi can see (e.g. the
NAS) and install from there.

Kodi must know the stream details: they are read when a video is played or, with the setting
*Media → Videos → Extract video information from files* on, during the library scan.

## Smart playlists

*Videos → Playlists → New smart playlist*, type *TV shows*, rule *Tag* *is* `4K`. Or save these
files in `userdata/playlists/video/`:

`Serien 4K.xsp`

```xml
<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>
<smartplaylist type="tvshows">
    <name>Serien 4K</name>
    <match>all</match>
    <rule field="tag" operator="is">
        <value>4K</value>
    </rule>
    <order direction="ascending">sorttitle</order>
</smartplaylist>
```

`Serien HD-SD.xsp` (every show that is not 4K)

```xml
<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>
<smartplaylist type="tvshows">
    <name>Serien HD/SD</name>
    <match>all</match>
    <rule field="tag" operator="isnot">
        <value>4K</value>
    </rule>
    <order direction="ascending">sorttitle</order>
</smartplaylist>
```

Only HD: `operator="is"` with the value `HD`.

## Continue watching widget

A video plugin (*Videos → Video add-ons → ResolutionTagger*) lists per TV show the one episode to
watch next, the show played last first:

```
plugin://service.resolutiontagger/?action=continue&filter=4k&limit=25    shows tagged 4K
plugin://service.resolutiontagger/?action=continue&filter=hd&limit=25    shows tagged HD or SD
plugin://service.resolutiontagger/?action=continue&filter=all&limit=25   all shows
plugin://service.resolutiontagger/                                       the three as folders
```

`limit` is optional (default from the settings, at most 200); the tag names come from the
settings. Which episode a show offers:

1. An unwatched episode with a resume point (the one played last if there are several).
2. Else the first unwatched episode after the last watched one (by season and episode). If only
   episodes before it are unwatched (gaps), the show is left out, unless *Respect gaps* is on.
   Specials (season 0) are ignored unless switched off.
3. A show watched completely is left out; so is a show not started yet.

The entries are real library episodes (database id and type are set), so Kodi's context menu,
the information dialog and the watched mark work, and playing one plays the file and asks Kodi's
own "resume from ..." question. Artwork: episode thumb, poster/fanart/clearlogo of the show (also
as `tvshow.*`); stream details are set, so skins show 4K/HDR/audio flags.

Few requests for a fast widget on a Fire TV: the shows and the episodes in progress in one
JSON-RPC batch, then the episodes of the started shows in batches of 10, the show played last
first, until the limit is reached. The result is kept for 30 s (setting) in a file in the
profile; the service clears it as soon as the library changes (an episode watched, a scan, new
tags). An empty result is an empty list, never an error.

**Thumbnails in Aeon Nox:** the skin offers the widget art *Thumb* only for library and playlist
widgets, not for add-on widgets. With *Episode thumb as fanart* (on by default) the plugin puts the
episode thumb into `fanart` (the show's fanart stays in `tvshow.fanart`), so choose the widget art
**FanArt** to see episode thumbnails. Switch the setting off to get the show's fanart there again.

### Add it as a widget (Aeon Nox and other skins with Skin Shortcuts)

1. *Settings → Skin → Customise main menu*, pick a menu entry, *Choose widget*.
2. *Add-ons → Video add-ons → ResolutionTagger*, then **Weiterschauen 4K** or
   **Weiterschauen HD/SD** (or *Weiterschauen alle*). The root lists them as folders, so the
   dialog can pick each one as the widget.
3. Or choose *Custom path* (*Custom widget*) and enter
   `plugin://service.resolutiontagger/?action=continue&filter=4k` or
   `plugin://service.resolutiontagger/?action=continue&filter=hd`.

## Settings

| Setting                       | Default  | Meaning                                                    |
|-------------------------------|----------|------------------------------------------------------------|
| Tag for 4K / HD / SD          | 4K/HD/SD | names of the tags                                          |
| Shows with mixed resolutions  | majority | majority, both tags, highest resolution                    |
| Check at startup              | on       | one run after the start                                    |
| Delay at startup              | 60 s     | (advanced level)                                           |
| Notification after a run      | on       | number of changed shows; after automatic runs only if something changed |
| Debug logging                 | off      | per show the counted classes in the Kodi log               |
| Check all shows now           |          | button; also *Programs → ResolutionTagger*                 |
| Widget: number of entries     | 25       | when the URL has no `limit`                                |
| Widget: ignore specials       | on       | season 0 does not count                                    |
| Widget: respect gaps          | off      | on: offer a skipped episode when nothing follows the last watched one |
| Widget: episode thumb as fanart | on     | widget art "FanArt" shows the episode thumb (see above)    |
| Widget: cache duration        | 30 s     | (advanced level) 0 switches the cache off                  |
| Thresholds (expert level)     | 3200/2000/1200/720 | 4K from width/height, HD from width/height       |

Log lines start with `[service.resolutiontagger]`.

## Code

| Module                  | Task                                                               |
|-------------------------|--------------------------------------------------------------------|
| `logic`                 | classification, choosing the tags, merging with foreign tags (pure) |
| `tagger`                | JSON-RPC and one run over the library                              |
| `config`                | settings as one value object                                       |
| `runtime`               | the service loop and the monitor; `menu` is the script entry       |
| `continuing`            | widget: which shows qualify, which episode each offers (pure)      |
| `routes`                | widget: URLs, parameters, the root folders (pure)                  |
| `widget`                | widget: JSON-RPC batches, list items, the plugin call (`default.py`) |
| `cache`                 | widget: the result file in the profile                             |

Tests: `tests/test_rt_logic.py` (pure logic: cinemascope, mixed shows, missing stream details,
foreign tags), `tests/test_rt_service.py` (fake JSON-RPC, service loop, entry points),
`tests/test_rt_continuing.py` (widget choice: started episode before next episode, several
started episodes, show watched completely, season change, specials, gaps, show without tag, empty
library; routes) and `tests/test_rt_widget.py` (batches, list items, cache, plugin call).
