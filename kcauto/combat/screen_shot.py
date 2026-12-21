"""One capture of the game screen for several asset checks.

kca.exists() captures its region on every call, and with poi every capture
is a whole game screenshot sent over the interaction service: checking seven
assets one after another took seven screenshots. A ScreenShot captures the
"kc" region (the whole game) once and matches each asset inside its own
region's part of that capture, the same way ImageMatch._match_template does.
"""

import cv2

import numpy as np

import util.coordinate_system as coordinate_system
import util.kca as kca_u
from constants import DEFAULT


class ScreenShot:
    BASE_REGION = "kc"
    _templates = {}

    def __init__(self):
        coor = coordinate_system.coor
        self.base = coor.get_region(self.BASE_REGION)
        capture = np.array(self.base.capture())
        # the same conversion as ImageMatch._match_template
        self.gray = cv2.cvtColor(capture, cv2.COLOR_BGR2GRAY)
        # exists()/click_existing(..., cached=True) on "kc" afterwards use this capture
        self.base._captured = self.gray

    @classmethod
    def _template(cls, asset):
        template = cls._templates.get(asset)
        if template is None:
            path = kca_u.kca._create_asset_path(asset)
            template = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
            if template is None:
                raise FileNotFoundError(path)
            cls._templates[asset] = template
        return template

    def part(self, region):
        """The part of the capture that region covers."""
        r = coordinate_system.coor.get_region(region)
        x0, y0 = int(r.x - self.base.x), int(r.y - self.base.y)
        x1, y1 = x0 + int(r.w), y0 + int(r.h)
        height, width = self.gray.shape[:2]
        if x0 < 0 or y0 < 0 or x1 > width or y1 > height:
            raise ValueError(f"Region {region} is outside the {self.BASE_REGION} capture.")
        return self.gray[y0:y1, x0:x1]

    def exists(self, region, asset, similarity=DEFAULT):
        """Like kca.exists(region, asset, similarity), without a new capture."""
        part = self.part(region)
        template = self._template(asset)
        if part.shape[0] < template.shape[0] or part.shape[1] < template.shape[1]:
            return False
        match = cv2.matchTemplate(part, template, cv2.TM_CCOEFF_NORMED)
        return cv2.minMaxLoc(match)[1] >= similarity
