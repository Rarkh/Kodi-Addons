# ResolutionTagger

Kodi 20+ add-on (Python 3, also on Fire TV) that tags every TV show in the video library with
**4K**, **HD** or **SD** by the real video resolution of its episodes. Smart playlists can then
filter shows by tag, no matter in which folder or on which drive they are.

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

`Serien HD.xsp`

```xml
<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>
<smartplaylist type="tvshows">
    <name>Serien HD</name>
    <match>all</match>
    <rule field="tag" operator="is">
        <value>HD</value>
    </rule>
    <order direction="ascending">sorttitle</order>
</smartplaylist>
```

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
| Thresholds (expert level)     | 3200/2000/1200/720 | 4K from width/height, HD from width/height       |

Log lines start with `[service.resolutiontagger]`.

## Code

| Module                  | Task                                                               |
|-------------------------|--------------------------------------------------------------------|
| `logic`                 | classification, choosing the tags, merging with foreign tags (pure) |
| `tagger`                | JSON-RPC and one run over the library                              |
| `config`                | settings as one value object                                       |
| `runtime`               | the service loop and the monitor; `menu` is the script entry       |

Tests: `tests/test_rt_logic.py` (pure logic: cinemascope, mixed shows, missing stream details,
foreign tags) and `tests/test_rt_service.py` (fake JSON-RPC, service loop, entry points).
