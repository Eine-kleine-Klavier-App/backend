"""Which digit a filled path of class Tuplet or Fingering draws. MuseScore draws these digits as
outlines of a text font, with no character code in the PDF, so a digit is told by its outline."""

import hashlib
from collections.abc import Sequence

from omr.read.kinds import Kind

type Point = tuple[float, float]

# the outline's digest and the digit; numbers of two digits (13, 16, 18, 24) are drawn as one
# path and are rare, so they are left without a label
_DIGITS: dict[str, Kind] = {
    "99426747ea83": Kind.DIGIT_3,
    "d9a8c1831da2": Kind.DIGIT_3,
    "23b981a727bd": Kind.DIGIT_6,
    "c2a2d80d19cb": Kind.DIGIT_6,
    "01266d66a0d7": Kind.DIGIT_3,
    "9d51176d60c4": Kind.DIGIT_2,
    "1615b104e577": Kind.DIGIT_7,
    "ebf9e4901a08": Kind.DIGIT_3,
    "32a54836d736": Kind.DIGIT_5,
    "25358a0b4e1b": Kind.DIGIT_4,
    "b3d94a5e1c2e": Kind.DIGIT_7,
    "c08a6c22a3a0": Kind.DIGIT_5,
    "cf553bee127c": Kind.DIGIT_8,
    "4e96fb317dba": Kind.DIGIT_2,
    "788e7fcfbfca": Kind.DIGIT_6,
    "5eebafec9802": Kind.DIGIT_3,
    "55a4b957c889": Kind.DIGIT_5,
    "40fa301f83b4": Kind.DIGIT_2,
    "f899882d1503": Kind.DIGIT_3,
    "6a5051e9d38a": Kind.DIGIT_5,
    "712d6efecd73": Kind.DIGIT_2,
    "7f3b316ee1b2": Kind.DIGIT_6,
    "3d588e8696d4": Kind.DIGIT_3,
    "e494775f0710": Kind.DIGIT_3,
    "0dc9dce0a04b": Kind.DIGIT_5,
    "3676a58dc240": Kind.DIGIT_2,
    "92610a526b13": Kind.DIGIT_6,
}


def outline_key(*, points: Sequence[Point]) -> str:
    """The same outline at any place and size gives the same key. ``points`` are those of the
    path, control points with the rest, in order."""
    left: float = min(x for x, _ in points)
    top: float = min(y for _, y in points)
    height: float = max(max(y for _, y in points) - top, 1e-6)
    scaled: str = ";".join(
        f"{round((x - left) / height * 20)},{round((y - top) / height * 20)}" for x, y in points
    )
    return hashlib.sha1(scaled.encode()).hexdigest()[:12]


def digit_of(*, points: Sequence[Point]) -> Kind | None:
    return _DIGITS.get(outline_key(points=points))


# the outline's key and the digit of a path of class Fingering, drawn in a text font with no
# character code in the PDF; read by eye from a picture of every outline in the exports of all
# fonts. A change of finger on one note ("4-1") is one path and is left without a label.
FINGERING_DIGITS: dict[str, Kind] = {
    "188339c16ade": Kind.DIGIT_4,
    "89d27cb0858a": Kind.DIGIT_3,
    "51afff3b94c6": Kind.DIGIT_5,
    "c6eee849f300": Kind.DIGIT_1,
    "a1ebb319face": Kind.DIGIT_2,
    "2def3ff34920": Kind.DIGIT_2,
    "f75a095e8695": Kind.DIGIT_2,
    "2d429a918489": Kind.DIGIT_3,
    "26de0f1e97ef": Kind.DIGIT_1,
    "4e66d9ef4a27": Kind.DIGIT_3,
    "0d7efd43edf4": Kind.DIGIT_4,
    "1b1db0bd6f90": Kind.DIGIT_2,
    "c197ac1036d5": Kind.DIGIT_5,
    "caf30838b1aa": Kind.DIGIT_5,
    "cefeb71fc2e2": Kind.DIGIT_2,
    "7d7e2bad7624": Kind.DIGIT_1,
    "4c945409310f": Kind.DIGIT_5,
    "dc3534f5844b": Kind.DIGIT_4,
    "db10081b2b9e": Kind.DIGIT_3,
    "cc3bd0740974": Kind.DIGIT_5,
    "706370e3b544": Kind.DIGIT_1,
    "6f3b4dc17bcd": Kind.DIGIT_4,
    "0cefc6c3c931": Kind.DIGIT_4,
    "39d97522d88b": Kind.DIGIT_1,
    "d6ec9eeba360": Kind.DIGIT_3,
    "5fbf0cf41960": Kind.DIGIT_5,
    "8bacafe3b827": Kind.DIGIT_2,
    "7cc6eec91439": Kind.DIGIT_2,
    "ad513965b1d3": Kind.DIGIT_5,
    "6c07aa4d7e4c": Kind.DIGIT_3,
    "fb0f69a506f1": Kind.DIGIT_5,
    "c0cfb1a938d8": Kind.DIGIT_3,
    "53a18b3b9353": Kind.DIGIT_3,
    "10dcda2c0814": Kind.DIGIT_5,
}
