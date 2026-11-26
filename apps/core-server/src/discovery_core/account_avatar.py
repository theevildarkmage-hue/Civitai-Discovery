"""Owner-only profile photo using the fixed Civitai creator read and local media relay."""

import re
import time
from threading import Event, Lock
from urllib.parse import quote

from .archive import approved_preview
from .module_media import MediaError, MediaRelay, MediaResult
from .social_gateway import SocialError, SocialGateway

MEDIA_KEY = re.compile(r"[A-Za-z0-9_-]{1,128}")
MEDIA_CDN = "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA"


def profile_picture(profile: object, owner: int) -> str | None:
    if (
        not isinstance(profile, dict)
        or type(profile.get("id")) is not int
        or profile["id"] != owner
    ):
        return None
    picture = profile.get("profilePicture")
    if not isinstance(picture, dict) or not isinstance(source := picture.get("url"), str):
        return None
    if MEDIA_KEY.fullmatch(source):
        name = picture.get("name")
        if (
            not isinstance(name, str)
            or not (0 < len(name) <= 128)
            or not name.isprintable()
            or name in (".", "..")
        ):
            name = "avatar.jpeg"
        source = f"{MEDIA_CDN}/{source}/width=160/{quote(name, safe='')}"
    return approved_preview(source)


class AccountAvatar:
    def __init__(self, social: SocialGateway, media: MediaRelay):
        self.social = social
        self.media = media
        self.lock = Lock()
        self.cached: tuple[int, float, MediaResult | None] | None = None

    def read(self, owner: int) -> MediaResult | None:
        if not self.lock.acquire(blocking=False):
            return None
        try:
            start = time.monotonic()
            previous = self.cached
            if previous and previous[0] == owner and previous[1] > start:
                return previous[2]
            self.cached = None
            result = None
            try:
                rows = self.social.trait_batch(
                    "user.getCreator", (owner,), owner, Event(), start + 5, lambda: True
                )
                if source := profile_picture(rows[0], owner):
                    result = self.media.read("account-avatar", source, "image", None, cover=True)
            except SocialError, MediaError:
                pass
            self.cached = (owner, start + (900 if result else 60), result)
            return result
        finally:
            self.lock.release()
