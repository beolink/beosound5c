"""Start a film on an Apple TV by pressing the keys a person would.

Streaming apps on tvOS do not let another device point them at a title:
links that name a film open the app and nothing more. What does work is the
remote: open the app, go to its search, type the title, play the first hit.

Three of the steps are confirmed by the Apple TV itself. It says when the
screen saver starts (so we know Back has taken us out of the app), when a
text field has focus, and what the field contains. The run stops at the
first step that does not answer as expected instead of pressing on blind.
What it cannot confirm is which film the first hit is.

Needs pyatv and a one-time pairing with the Apple TV, see docs/films.md.
"""

import asyncio
import logging

log = logging.getLogger(__name__)

NETFLIX = "com.netflix.Netflix"

SCAN_TIMEOUT = 8       # finding the Apple TV on the network
SESSION_SETTLE = 1.5   # keys sent sooner than this after connecting are lost
KEY_GAP = 1.2          # between Back presses
MAX_BACKS = 8          # more than any path out of an app has been seen to need
LAUNCH_WAIT = (4.0, 7.0)   # per attempt: an app that was slow gets longer
FOCUS_TIMEOUT = 4
RESULTS_WAIT = 3.0     # search results arriving after the last letter
TITLE_PAGE_WAIT = 3.0

SCREENSAVER = "Screensaver"
ASLEEP = "Asleep"


class StartFailed(Exception):
    """The film was not started. `reason` is a short code for the UI."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(detail or reason)
        self.reason = reason


def unavailable_reason() -> str | None:
    """Why films cannot be started on this machine, or None if they can."""
    try:
        import pyatv  # noqa: F401
    except Exception as e:
        return f"pyatv is not usable ({type(e).__name__}: {e})"
    return None


class Remote:
    """The parts of a connected Apple TV the key sequences need.

    Wraps pyatv so that the sequences below can be run against a fake.
    """

    def __init__(self, atv):
        from pyatv.const import Protocol
        self._atv = atv
        self._rc = atv.remote_control
        self._kb = atv.keyboard
        companion = atv.power.get(Protocol.Companion)
        self._api = getattr(companion, "api", None)

    async def key(self, name: str):
        await getattr(self._rc, name)()

    async def launch(self, bundle_id: str):
        await self._atv.apps.launch_app(bundle_id)

    async def attention(self) -> str:
        """Asleep, Screensaver, Awake or Idle; Unknown if it will not say."""
        if self._api is None:
            return "Unknown"
        try:
            return (await self._api.fetch_attention_state()).name
        except Exception as e:
            log.debug("Attention state not available: %s", e)
            return "Unknown"

    def text_focus(self) -> str:
        return self._kb.text_focus_state.name

    async def text_set(self, text: str):
        await self._kb.text_set(text)

    async def text_get(self) -> str | None:
        return await self._kb.text_get()

    async def wake(self):
        await self._atv.power.turn_on()


async def _wait_focus(remote, want: str, sleep) -> bool:
    waited = 0.0
    while waited < FOCUS_TIMEOUT:
        if remote.text_focus() == want:
            return True
        await sleep(0.15)
        waited += 0.15
    return remote.text_focus() == want


async def leave_app(remote, sleep) -> int:
    """Press Back until the Apple TV's screen saver starts.

    Back walks out of whatever the app was showing, then out of the app to
    the home screen, and one more Back there starts the screen saver, which
    is the one thing along that path the Apple TV reports. Returns how many
    presses it took.
    """
    for presses in range(1, MAX_BACKS + 1):
        await remote.key("menu")
        await sleep(KEY_GAP)
        if await remote.attention() == SCREENSAVER:
            return presses
    raise StartFailed("stuck_in_app",
                      f"{MAX_BACKS} Back presses did not reach the home screen")


async def open_fresh(remote, bundle_id: str, wait: float, sleep):
    """Bring the app to its start page, whatever it was showing before.

    An app that is merely brought forward resumes where it was left: on a
    title page, in a film, three menus deep. Backing all the way out first
    makes the next launch start from the top.
    """
    state = await remote.attention()
    if state == ASLEEP:
        await remote.wake()
        await sleep(2.0)
    if state != SCREENSAVER:
        await remote.launch(bundle_id)
        await sleep(2.5)
        presses = await leave_app(remote, sleep)
        log.info("Out of the app after %d Back presses", presses)
    await remote.launch(bundle_id)
    await sleep(wait)


async def netflix_open_search(remote, sleep) -> bool:
    """From Netflix's start page to its search field. True if the Apple TV
    confirms the field has focus.

    If Netflix was asking who is watching instead, the same three keys pick
    the first profile, and the answer is False.
    """
    await remote.key("left")     # Home -> Search in the top row
    await sleep(1.2)
    await remote.key("select")   # open the search screen
    await sleep(2.5)
    await remote.key("down")     # onto the text field
    return await _wait_focus(remote, "Focused", sleep)


async def netflix_type_and_play(remote, title: str, sleep):
    await remote.text_set(title)
    await sleep(0.8)
    got = await remote.text_get()
    if got != title:
        raise StartFailed("typing_failed",
                          f"the search field holds {got!r}, not {title!r}")
    await sleep(RESULTS_WAIT)
    await remote.key("down")     # onto the first hit
    if not await _wait_focus(remote, "Unfocused", sleep):
        raise StartFailed("no_results",
                          "the cursor never left the search field")
    await sleep(1.0)
    await remote.key("select")   # the film's page, with Play highlighted
    await sleep(TITLE_PAGE_WAIT)
    await remote.key("select")   # Play


async def start_on_netflix(remote, title: str, sleep=asyncio.sleep):
    """Search Netflix for `title` and play the first hit."""
    await sleep(SESSION_SETTLE)
    for attempt, wait in enumerate(LAUNCH_WAIT, start=1):
        await open_fresh(remote, NETFLIX, wait, sleep)
        if await netflix_open_search(remote, sleep):
            break
        # Most likely Netflix asked who is watching and the keys chose the
        # first profile. Starting over now lands on the start page.
        log.info("Search field not reached on attempt %d", attempt)
    else:
        raise StartFailed("no_search_field",
                          "Netflix's search field never got focus")
    await netflix_type_and_play(remote, title, sleep)


STARTERS = {
    "netflix": start_on_netflix,
}


class AppleTV:
    """One paired Apple TV, connected to for the length of one request."""

    def __init__(self, identifier: str, credentials: str):
        self.identifier = identifier
        self._credentials = credentials
        self._lock = asyncio.Lock()

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    async def _connect(self):
        import pyatv
        from pyatv.const import Protocol
        loop = asyncio.get_running_loop()
        try:
            found = await pyatv.scan(loop, identifier=self.identifier,
                                     timeout=SCAN_TIMEOUT)
        except Exception as e:
            raise StartFailed("tv_not_found", f"{type(e).__name__}: {e}")
        if not found:
            raise StartFailed("tv_not_found",
                              f"no Apple TV with id {self.identifier} answered")
        conf = found[0]
        conf.set_credentials(Protocol.Companion, self._credentials)
        try:
            return await pyatv.connect(conf, loop)
        except Exception as e:
            raise StartFailed("tv_refused", f"{type(e).__name__}: {e}")

    async def start_film(self, service: str, title: str):
        """Start `title` in `service`'s app. Raises StartFailed."""
        starter = STARTERS.get(service)
        if starter is None:
            raise StartFailed("service_unsupported",
                              f"no key sequence for {service!r}")
        if self.busy:
            raise StartFailed("busy", "another film is being started")
        async with self._lock:
            atv = await self._connect()
            try:
                await starter(Remote(atv), title)
            except StartFailed:
                raise
            except Exception as e:
                raise StartFailed("tv_error", f"{type(e).__name__}: {e}")
            finally:
                atv.close()
                await asyncio.sleep(0.3)
