"""Funny filters: pictures that stick to a face, bent faces and other colours.

A filter changes a decoded picture in place, in the video's own format (NV12: brightness in
full size, colour in half size). It only touches the part it needs, so it costs little time.
Everything except `choose` runs on the receiver's thread.
"""

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

ASSETS = Path(__file__).parent / "assets"
PICTURES = ASSETS / "filters"

# More threads are hardly faster but cost more, and the game needs the processor too.
cv2.setNumThreads(1)
cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)


@dataclass
class Face:
    """Where a face is. Lengths on it are counted in `size`, about the distance between the eyes."""

    points: np.ndarray  # both eyes, nose, both corners of the mouth, in pixels

    def __post_init__(self):
        left_eye, right_eye, _, left_mouth, right_mouth = self.points
        self.eyes = (left_eye + right_eye) / 2
        self.mouth = (left_mouth + right_mouth) / 2
        between = right_eye - left_eye
        distance = float(np.hypot(*between))
        # The eyes get closer when the head turns, so the way down to the mouth counts too.
        self.size = max(distance, float(np.hypot(*(self.mouth - self.eyes))) / 1.1, 1.0)
        self.right = between / distance if distance > 0 else np.array([1.0, 0.0])
        self.down = np.array([-self.right[1], self.right[0]])

    def place(self, across: float, up: float) -> np.ndarray:
        """A point on the head, counted from between the eyes."""
        return self.eyes + (across * self.right - up * self.down) * self.size


class FaceFinder:
    """Finds the faces and keeps them from trembling.

    It searches every second picture. In between, faces go on moving the way they did, which
    halves the work and can't be seen.
    """

    LONG_SIDE = 320  # the whole picture is searched in this size
    CROP = 160  # the surroundings of a known face are searched in this size
    CROP_AREA = 4.2  # how much that is, in face sizes. With more around it, the result trembles.
    FULL_SEARCH_EVERY = 60  # pictures, to notice when somebody joins
    KEEP = 10  # searches that a lost face stays for

    def __init__(self):
        model = str(ASSETS / "face_finder.onnx")
        self._whole = cv2.FaceDetectorYN.create(model, "", (self.LONG_SIDE, self.LONG_SIDE), 0.6)
        self._crop = cv2.FaceDetectorYN.create(model, "", (self.CROP, self.CROP), 0.5)
        self._whole_size = None
        self._known: list[np.ndarray] = []
        self._speeds: list[np.ndarray] = []  # per picture
        self._missing = self.KEEP
        self._count = 0
        self._area = np.zeros(2), 0.0  # middle and size of the last close search

    def find(self, luma: np.ndarray, chroma: np.ndarray) -> list[Face]:
        self._count += 1
        self._known = [points + speed for points, speed in zip(self._known, self._speeds)]
        # With nobody there, looking even less often saves work.
        if self._count % (2 if self._known else 4) == 0:
            self._search(luma, chroma)
        return [Face(points) for points in self._known]

    def _search(self, luma, chroma):
        whole = []
        if len(self._known) != 1 or self._count % self.FULL_SEARCH_EVERY == 0:
            whole = self._search_whole(luma, chroma)
        near = []
        if len(self._known) == 1 and len(whole) < 2:
            # Much more exact, so a single face is always taken from here.
            near = self._search_near(luma, chroma, Face(self._known[0]))
        found = near or whole or self._search_whole(luma, chroma)
        if found:
            followed = [self._follow(points) for points in found]
            self._known = [points for points, _ in followed]
            self._speeds = [speed for _, speed in followed]
            self._missing = 0
            return
        self._speeds = [np.zeros(2) for _ in self._known]
        self._missing += 1
        if self._missing > self.KEEP:
            self._known = []

    def _search_whole(self, luma, chroma) -> list[np.ndarray]:
        height, width = luma.shape
        scale = self.LONG_SIDE / max(width, height)
        size = (round(width * scale / 2) * 2, round(height * scale / 2) * 2)
        if size != self._whole_size:
            self._whole.setInputSize(size)
            self._whole_size = size
        return self._detect(self._whole, _small_colour(luma, chroma, size), (0, 0), (width / size[0], height / size[1]))

    def _search_near(self, luma, chroma, face: Face) -> list[np.ndarray]:
        height, width = luma.shape
        # The result depends a little on the area. So that stays until the face really moves,
        # otherwise a resting face would tremble.
        middle, size = (face.eyes + face.mouth) / 2, face.size
        old_middle, old_size = self._area
        if np.abs(middle - old_middle).max() > 0.25 * size or not 0.87 < size / max(old_size, 1) < 1.15:
            self._area = middle, size
        middle, size = self._area
        half = size * self.CROP_AREA / 2
        x0, y0 = (max(0, int(value - half) & ~1) for value in middle)
        x1, y1 = (min(limit, int(value + half) & ~1) for value, limit in zip(middle, (width, height)))
        if x1 - x0 < 16 or y1 - y0 < 16:
            return []
        scale = self.CROP / max(x1 - x0, y1 - y0)
        size = tuple(max(2, int(length * scale / 2) * 2) for length in (x1 - x0, y1 - y0))
        part = _small_colour(luma[y0:y1, x0:x1], chroma[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2], size)
        picture = np.full((self.CROP, self.CROP, 3), 114, np.uint8)
        picture[: size[1], : size[0]] = part
        found = self._detect(self._crop, picture, (x0, y0), ((x1 - x0) / size[0], (y1 - y0) / size[1]))
        return found[:1]

    @staticmethod
    def _detect(detector, picture, offset, scale) -> list[np.ndarray]:
        faces = detector.detect(picture)[1]
        if faces is None:
            return []
        # The most certain ones first: x, y, width, height, five points, certainty.
        return [face[4:14].reshape(5, 2).astype(np.float64) * scale + offset for face in faces[:4]]

    def _follow(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Where the face is drawn now, and its speed. A moving face is followed at once, but
        the tiny jumps of a resting one are smoothed."""
        size = Face(points).size
        distances = [float(np.abs(points - known).mean()) / size for known in self._known]
        nearest = int(np.argmin(distances)) if distances else None
        if nearest is None or distances[nearest] > 0.5:
            return points, np.zeros(2)  # Somebody new.
        expected, speed = self._known[nearest], self._speeds[nearest]
        change = min(1.0, 0.2 + distances[nearest] * 10) * (points - expected)
        # One speed for the whole face. The single points are too uncertain for one each.
        return expected + change, speed + change.mean(axis=0) / 2


def _small_colour(luma, chroma, size) -> np.ndarray:
    small_luma = cv2.resize(luma, size, interpolation=cv2.INTER_AREA)
    small_chroma = cv2.resize(chroma, (size[0] // 2, size[1] // 2), interpolation=cv2.INTER_AREA)
    return cv2.cvtColorTwoPlane(small_luma, small_chroma, cv2.COLOR_YUV2BGR_NV12)


def _bgr_to_yuv(bgr: np.ndarray) -> np.ndarray:
    """HD video colours (BT.709), as the iPhone sends them."""
    blue, green, red = np.moveaxis(bgr.astype(np.float32) / 255, -1, 0)
    luma = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    return np.stack([16 + 219 * luma, 128 + 224 * (blue - luma) / 1.8556, 128 + 224 * (red - luma) / 1.5748], axis=-1)


class Filter:
    needs_face = True

    def draw(self, luma: np.ndarray, chroma: np.ndarray, face: Face | None):
        raise NotImplementedError


class Sticker(Filter):
    """A picture on the face. `width` and `up` are in face sizes, `hold` is the part of the
    picture (0 to 1, from its top left corner) that sits on that point."""

    def __init__(self, picture: str, width: float, up: float = 0, hold: tuple[float, float] = (0.5, 0.5)):
        self.picture = PICTURES / f"{picture}.png"
        self.width, self.up, self.hold = width, up, hold
        self._sizes: list[tuple[list[np.ndarray], list[np.ndarray]]] = []  # brightness and colour, each with alpha

    def _load(self):
        image = cv2.imdecode(np.fromfile(self.picture, np.uint8), cv2.IMREAD_UNCHANGED)
        # Without the empty border, so that sizes and places mean what is visible.
        x, y, width, height = cv2.boundingRect((image[..., 3] > 8).astype(np.uint8))
        image = image[y : y + height, x : x + width]
        alpha = image[..., 3:].astype(np.float32)
        ready = np.concatenate([_bgr_to_yuv(image[..., :3]) * alpha / 255, alpha], axis=-1)
        # One see-through pixel around it gives soft edges.
        ready = cv2.copyMakeBorder(np.rint(ready).astype(np.uint8), 1, 1, 1, 1, cv2.BORDER_CONSTANT)
        while True:
            y, u, v, a = cv2.split(ready)
            self._sizes.append(([y, a], [u, v, a]))
            if min(ready.shape[:2]) <= 40:
                break
            ready = cv2.resize(ready, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)

    def draw(self, luma, chroma, face):
        if not self._sizes:
            self._load()
        wanted = self.width * face.size
        image = next((image for image in reversed(self._sizes) if image[0][0].shape[1] >= wanted), self._sizes[0])
        rows, columns = image[0][0].shape
        scale = wanted / columns
        turn = np.stack([face.right, face.down], axis=1) * scale
        start = face.place(0, self.up) - turn @ (self.hold[0] * columns, self.hold[1] * rows)

        corners = start + np.array([[0, 0], [columns, 0], [0, rows], [columns, rows]]) @ turn.T
        x0, y0 = (max(0, int(np.floor(value)) & ~1) for value in corners.min(axis=0))
        x1, y1 = (
            min(limit & ~1, (int(np.ceil(value)) + 1) & ~1)
            for value, limit in zip(corners.max(axis=0), luma.shape[::-1])
        )
        if x1 <= x0 or y1 <= y0:
            return
        bright, colour = image
        self._put(luma[y0:y1, x0:x1], bright, turn, start - (x0, y0))
        self._put(chroma[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2], colour, turn / 2, (start - (x0, y0)) / 2)

    @staticmethod
    def _put(below, image, turn, start):
        """`image` is a list of channels. The last one is alpha, the others are already weakened by it."""
        rows, columns = below.shape[:2]
        # Pixels are counted from their middle.
        start = start + (turn.sum(axis=1) - 1) / 2
        matrix = np.column_stack([turn, start])
        # One by one, because OpenCV is five times slower with two channels at once.
        channels = [cv2.warpAffine(channel, matrix, (columns, rows), flags=cv2.INTER_LINEAR) for channel in image]
        see_through = cv2.bitwise_not(channels[-1])
        if below.ndim == 3:
            see_through = cv2.merge([see_through, see_through])
        below[:] = cv2.add(cv2.multiply(below, see_through, scale=1 / 255), cv2.merge(channels[:-1]))


class Bend(Filter):
    """Bends a round part of the picture. Each spot has a place on the face and a radius in face sizes."""

    GRID = 96

    def __init__(self, spots, bulge: float = 0, swirl: float = 0):
        """`bulge` above 0 makes things bigger and below 0 smaller, `swirl` turns them (radians)."""
        self.spots = spots
        steps = (np.arange(self.GRID, dtype=np.float32) + 0.5) / self.GRID * 2 - 1
        x, y = np.meshgrid(steps, steps)
        strength = np.clip(1 - x * x - y * y, 0, 1) ** 2  # fades out to nothing at the rim
        size = 1 - bulge * strength
        angle = swirl * strength
        self._shift_x = size * (np.cos(angle) * x - np.sin(angle) * y) - x
        self._shift_y = size * (np.sin(angle) * x + np.cos(angle) * y) - y
        self._sizes: list[float] = []  # of the last faces
        self._maps: dict[int, tuple[np.ndarray, np.ndarray]] = {}

    def draw(self, luma, chroma, face):
        size = self._similar_size(face.size)
        for across, up, radius in self.spots:
            middle = face.place(across, up)
            radius *= size
            self._bend(luma, middle, radius)
            self._bend(chroma, middle / 2, radius / 2)

    def _similar_size(self, size: float) -> float:
        """A size used before if it's close enough, because making new maps takes long."""
        nearest = min(self._sizes, key=lambda known: abs(known - size), default=0.0)
        if abs(nearest - size) > 0.06 * size:
            self._sizes = [*self._sizes[-3:], size]
            return size
        return nearest

    def _bend(self, plane, middle, radius):
        length = max(4, round(2 * radius))
        x, y = (int(value) for value in np.rint(middle - length / 2))
        x0, y0 = max(x, 0), max(y, 0)
        x1, y1 = min(x + length, plane.shape[1]), min(y + length, plane.shape[0])
        if x1 - x0 < 2 or y1 - y0 < 2:
            return
        # The maps count from the corner of the whole square, also when a part of it is cut off.
        # Everything they point at lies inside the circle, so only the picture's edge can be missing.
        inside = np.s_[y0 - y : y1 - y, x0 - x : x1 - x]
        map_x, map_y = (values[inside] for values in self._maps_for(length))
        if x0 > x:
            map_x = cv2.subtract(map_x, float(x0 - x))
        if y0 > y:
            map_y = cv2.subtract(map_y, float(y0 - y))
        part = plane[y0:y1, x0:x1]
        part[:] = cv2.remap(part, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    def _maps_for(self, length: int) -> tuple[np.ndarray, np.ndarray]:
        if length not in self._maps:
            if len(self._maps) >= 8:  # brightness and colour of four sizes
                self._maps.pop(next(iter(self._maps)))
            size = (length, length)
            along = np.arange(length, dtype=np.float32)
            map_x, map_y = cv2.resize(self._shift_x, size), cv2.resize(self._shift_y, size)
            map_x *= length / 2
            map_x += along
            map_y *= length / 2
            map_y += along[:, None]
            self._maps[length] = map_x, map_y
        return self._maps[length]


class Colours(Filter):
    """New colours that depend only on how bright each point is."""

    needs_face = False

    def __init__(self, *bgr: tuple[int, int, int]):
        """From dark to bright, evenly spread."""
        steps = np.linspace(0, len(bgr) - 1, 256)
        table = np.stack([np.interp(steps, range(len(bgr)), channel) for channel in zip(*bgr)], axis=-1)
        # The video's brightness goes from 16 to 235.
        table = table[np.clip((np.arange(256) - 16) * 255 / 219, 0, 255).astype(int)]
        self._table = np.rint(_bgr_to_yuv(table)).astype(np.uint8)

    def draw(self, luma, chroma, face):
        half = cv2.resize(luma, (luma.shape[1] // 2, luma.shape[0] // 2), interpolation=cv2.INTER_AREA)
        chroma[:] = cv2.merge([cv2.LUT(half, self._table[:, 1]), cv2.LUT(half, self._table[:, 2])])
        luma[:] = cv2.LUT(luma, self._table[:, 0])


class Negative(Filter):
    needs_face = False

    def draw(self, luma, chroma, face):
        for plane in (luma, chroma):
            plane[:] = cv2.bitwise_not(plane)


class Pixels(Filter):
    needs_face = False

    def draw(self, luma, chroma, face):
        # 80 blocks along the longer side. They have whole numbers of pixels, which is much faster.
        block = max(luma.shape) // 80
        for plane, step in ((luma, block), (chroma, block // 2)):
            height, width = plane.shape[:2]
            small = cv2.resize(plane, (width // step, height // step), interpolation=cv2.INTER_AREA)
            plane[:] = cv2.resize(small, (width, height), interpolation=cv2.INTER_NEAREST)


def _mask(picture: str, width: float = 4.1, up: float = 0.0) -> Sticker:
    return Sticker(picture, width, up)


def _hat(picture: str, width: float, up: float) -> Sticker:
    return Sticker(picture, width, up, hold=(0.5, 1))


FACE = (0, -0.4)  # its middle

GALLERY: dict[str, dict[str, Filter]] = {
    "Faces": {
        "Clown": _mask("clown_face", 4.5),
        "Alien": _mask("alien"),
        "Robot": _mask("robot", 4.6, 0.2),
        "Dog": _mask("dog_face", 4.4),
        "Cat": _mask("cat_face", 4.3, 0.2),
        "Fox": _mask("fox", 4.3, 0.2),
        "Bear": _mask("bear", 4.5),
        "Panda": _mask("panda", 4.5),
        "Lion": _mask("lion", 4.6),
        "Tiger": _mask("tiger_face", 4.4),
        "Monkey": _mask("monkey_face", 5.0),
        "Pig": _mask("pig_face", 4.7),
        "Cow": _mask("cow_face", 4.7),
        "Rabbit": _mask("rabbit_face", 4.5, 0.7),
        "Hamster": _mask("hamster", 4.5, 0.2),
        "Frog": _mask("frog", 4.5),
        "Pumpkin": _mask("jack-o-lantern", 4.6, 0.1),
        "Skull": _mask("skull"),
        "Devil": _mask("angry_face_with_horns", 4.5),
        "Ogre": _mask("ogre", 4.7),
        "Goblin": Sticker("goblin", 4.4, 0, hold=(0.42, 0.5)),
        "Poo": _mask("pile_of_poo", 4.7, 0.5),
        "Disguise": _mask("disguised_face"),
        "Hearts": _mask("smiling_face_with_heart-eyes"),
        "Money": _mask("money-mouth_face"),
        "Mind blown": _mask("exploding_head", 4.4, 0.6),
    },
    "On you": {
        "Sunglasses": Sticker("sunglasses", 2.7, 0, hold=(0.5, 0.42)),
        "Glasses": Sticker("glasses", 2.7, 0, hold=(0.5, 0.5)),
        "Googly eyes": Sticker("eyes", 2.4),
        "Pig nose": Sticker("pig_nose", 1.25, -0.6),
        "Lips": Sticker("mouth", 1.7, -1.1),
        "Top hat": _hat("top_hat", 3.6, 0.85),
        "Crown": _hat("crown", 2.7, 1.15),
        "Graduate": Sticker("graduation_cap", 4.0, 1.75),
        "Sun hat": _hat("womans_hat", 4.6, 0.6),
        "Bow": Sticker("ribbon", 2.2, 2.0),
        "Duck": _hat("duck", 2.6, 1.45),
        "Chicken": _hat("chicken", 2.3, 1.45),
        "Crab": Sticker("crab", 2.8, 2.3),
        "Tree": _hat("christmas_tree", 2.2, 1.45),
        "On fire": _hat("fire", 2.9, 1.0),
    },
    "Bent": {
        "Big eyes": Bend([(-0.5, 0, 0.75), (0.5, 0, 0.75)], bulge=0.55),
        "Big mouth": Bend([(0, -1.1, 1.3)], bulge=0.6),
        "Big nose": Bend([(0, -0.55, 0.8)], bulge=0.6),
        "Balloon": Bend([(*FACE, 2.9)], bulge=0.5),
        "Tiny face": Bend([(*FACE, 2.9)], bulge=-0.9),
        "Swirl": Bend([(*FACE, 2.4)], swirl=2.2),
    },
    "Colours": {
        "Black and white": Colours((0, 0, 0), (255, 255, 255)),
        "Old photo": Colours((10, 20, 35), (110, 145, 175), (215, 240, 255)),
        "Heat": Colours((90, 0, 0), (170, 0, 110), (30, 30, 230), (0, 190, 255), (230, 255, 255)),
        "Night vision": Colours((0, 10, 0), (30, 150, 20), (190, 255, 170)),
        "Negative": Negative(),
        "Pixels": Pixels(),
    },
}
FILTERS = {name: item for group in GALLERY.values() for name, item in group.items()}


class FilterStage:
    """Puts the chosen filter on the live pictures. Costs nothing while none is chosen."""

    def __init__(self):
        self.chosen: str | None = None
        self._finder: FaceFinder | None = None

    def choose(self, name: str | None):
        self.chosen = name if name in FILTERS else None

    def apply(self, frame):
        """Changes an NV12 picture that nobody else has seen yet."""
        chosen = FILTERS.get(self.chosen)
        if chosen is None:
            return
        luma, chroma = _planes(frame)
        try:
            if not chosen.needs_face:
                chosen.draw(luma, chroma, None)
                return
            if self._finder is None:
                self._finder = FaceFinder()
            for face in self._finder.find(luma, chroma):
                chosen.draw(luma, chroma, face)
        except cv2.error:
            self.choose(None)  # The video is worth more than the filter.


def _planes(frame) -> tuple[np.ndarray, np.ndarray]:
    """The picture's own memory, without the unused bytes at the end of each row."""
    luma, chroma = (np.frombuffer(plane, np.uint8).reshape(-1, plane.line_size) for plane in frame.planes)
    width, height = frame.width, frame.height
    return luma[:height, :width], chroma[: height // 2, :width].reshape(height // 2, width // 2, 2)


def example(item: Filter) -> np.ndarray:
    """A small picture (RGBA) of what the filter does, for the gallery."""
    image = cv2.imdecode(np.fromfile(PICTURES / "person.png", np.uint8), cv2.IMREAD_UNCHANGED)
    alpha = image[..., 3]
    yuv = np.rint(_bgr_to_yuv(image[..., :3])).astype(np.uint8)
    luma = yuv[..., 0].copy()
    chroma = cv2.resize(yuv[..., 1:], (128, 128), interpolation=cv2.INTER_AREA)
    # Where the eyes, the nose and the mouth of this picture are.
    face = Face(np.array([(93, 132), (163, 132), (128, 167), (99, 191), (157, 191)], np.float64))
    item.draw(luma, chroma, face)
    if isinstance(item, Bend):
        halves = np.dstack([cv2.resize(alpha, (128, 128)), cv2.resize(alpha, (128, 128))])
        item.draw(alpha, halves, face)
    bgr = cv2.cvtColorTwoPlane(luma, chroma, cv2.COLOR_YUV2BGR_NV12)
    return np.dstack([cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), alpha])
