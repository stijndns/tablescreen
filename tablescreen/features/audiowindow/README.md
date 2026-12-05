# Audiowindow

The audiowindow feature is the original core of the project: it shows images on a window, plays music, and shows a timer and HTML pages for puzzles. It is the simplest feature and the one most sessions start with, so its commands have no prefix.

## Images

`show <file>` shows an image from `assets/images` on the window this feature is configured to use (`mainscreen` by default). The image is scaled to fit the window with its proportions kept, so black bars can appear at the sides or at the top and bottom. Any format Pillow can read is supported. Subfolders work, and tab completion helps with the file names.

The combat screen uses the same window by default. Whichever was shown last is visible: `show` takes the window over from the combat screen, and `combat show` gives it back.

## Timer

For timed puzzles, a timer can be shown in large digits in the middle of the window, over the image. `timer up` counts up from 0:00; `timer down <time>` counts down, for example `timer down 10:00`, `timer down 1:30:00` (hours:minutes:seconds) or `timer down 90` (seconds). Starting a timer replaces the one that is running and brings the window back from the combat screen.

`timer pause` stops the clock and keeps the digits on the screen; `timer resume` carries on. `timer add <time>` puts more time on the clock and `timer add -<time>` takes some off (`timer add -0:30`); a timer never goes below 0:00. `timer hide` takes it off the screen while it keeps counting (or stays paused), and `timer show` puts it back, which also brings the window back from the combat screen. `timer stop` removes the timer altogether. `timer` on its own prints the current time in the console, also while the timer is hidden.

When a countdown reaches 0:00 it stops there, the digits turn red and blink, and the console says "The timer ran out.", also while it is hidden. It makes no sound. Adding time to it starts it again. Times go up to 99:59:59 and are shown as minutes:seconds, or hours:minutes:seconds from an hour on.

The digits are white with a black outline so they stay readable on any image, and they grow and shrink with the window. They are drawn from the clock, not counted, so the timer keeps time exactly, also through pauses.

## HTML pages

For puzzles built as a web page (HTML with CSS and JavaScript), `html <file>` opens a page from `assets/pages` in a browser, fullscreen on the monitor the window is on, without an address bar or tabs. Players can click and type in it as on any web page. `html <folder>` opens the folder's `index.html`, so a page with its own images and scripts can sit in a folder of its own, and the `.html` may be left off: `html dobbelduel` opens `assets/pages/dobbelduel/index.html` or `assets/pages/dobbelduel.html`. A web address (`html https://example.org/puzzle`) works too. Tab completion helps with the names.

`html close` closes the page, and the window underneath is visible again; closing the application closes it too. Opening another page replaces the one that is open. `html` on its own prints which page is open. The page can also be closed on the screen itself with Alt+F4.

The page opens in Microsoft Edge or Google Chrome, whichever is found first, in a browser profile of its own, so a browser that is already open for other things is left alone. Another Chromium-based browser can be set with `browser` in the configuration:

```toml
[features.audiowindow]
browser = "C:/Program Files/BraveSoftware/Brave-Browser/Application/brave.exe"
```

Without Edge or Chrome the page opens in the default browser instead; it then has to be moved to the screen and made fullscreen with F11 by hand, and `html close` can't close it.

## Music

`play <file>` plays a music file or sound effect from `assets/audio`. MP3, WAV and OGG are supported. Starting a new file replaces the one that is playing.

`volume` prints the current volume; `volume <0-100>` sets it. The audio system starts with the first `play`, so the volume can only be read or set after something has been played. Once set, it is kept for the rest of the session, also when a new file is started. `stop` stops playback.

Audio is played through pygame-ce and does not depend on the windows; it keeps playing when a window is hidden or minimised.

## Window controls

`fullscreen` makes the window borderless and fills the monitor it is on. `minimize` minimises it. `restore` returns it to its default size from the configuration, and also brings it back after it has been closed with its close button; its contents are kept while it is closed.

## Commands

| Command                     | Description                                          |
| --------------------------- | ---------------------------------------------------- |
| `show <file>`               | Show an image from `assets/images`                   |
| `play <file>`               | Play a file from `assets/audio`                      |
| `stop`                      | Stop playback                                        |
| `volume` / `volume <0-100>` | Print or set the volume                              |
| `timer up`                  | Show a timer counting up from 0:00                   |
| `timer down <time>`         | Count down from `10:00`, `1:30:00` or `90` (seconds) |
| `timer pause` / `resume`    | Stop the clock, or carry on                          |
| `timer add <time>`          | More time; `timer add -<time>` for less              |
| `timer hide` / `show`       | Off the screen (it keeps counting), or back on       |
| `timer stop`                | Remove the timer                                     |
| `timer`                     | Print the current time                               |
| `html <file>`               | Open a page from `assets/pages`, fullscreen          |
| `html close`                | Close the page                                       |
| `fullscreen`                | Borderless fullscreen on the current monitor         |
| `minimize`                  | Minimise the window                                  |
| `restore`                   | Default size; reopens the window after it was closed |

## Files

| File          | Contents                                                  |
| ------------- | --------------------------------------------------------- |
| `__init__.py` | The feature: commands, window controls and tab completion |
| `view.py`     | Draws an image, scaled to fit, and the timer over it      |
| `timer.py`    | The timer's time: counting, pausing, adding; no drawing   |
| `audio.py`    | Music playback and volume                                 |
| `page.py`     | HTML pages: finding the file and starting the browser     |
