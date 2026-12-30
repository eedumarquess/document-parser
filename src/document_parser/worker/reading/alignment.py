"""Finds where the page of the template is in the scanned page, by its printed labels (ADR 0004).

The scanner shifts, tilts and scales the sheet. The labels the OCR found say how, and every position
of the template is converted before it is read. A page is only read when the labels prove the fit:
reading the wrong place is worse than not reading.

Points are complex numbers, because multiplying by one tilts and scales at the same time.
"""

import cmath
import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations

from ...infrastructure.native_tools import RecognizedWord
from ...templates.engines import AnchorDefinition
from ...templates.text_folding import only_letters

# Shares of the longest side of the page.
_ROUGH_DISTANCE = 0.015  # how far a label may be from the first estimate, made from only two labels
_FINE_DISTANCE = 0.004  # and from the final fit
_MAX_POSITION_ERROR = 0.0008
_MAX_REACH = 0.25  # how far from the area of the labels something can be read
_MIN_NOISE = 0.0005  # the box of a word is never more exact than this
_MIN_PAIR_DISTANCE = 0.1  # two labels close together say little about the tilt

_MAX_TILT = math.radians(10)
_SCALES = (0.6, 1.6)
_MAX_REPEATS = 4  # a text that is all over the page does not say where it is


@dataclass(frozen=True, slots=True)
class Placement:
    """Converts a position of the template (fraction of the page) to pixels of the scanned page."""

    size: tuple[int, int]
    turn: complex
    shift: complex

    def locate(self, across: float, down: float) -> tuple[float, float]:
        place = self.turn * _in_pixels((across, down), self.size) + self.shift
        return place.real, place.imag


@dataclass(frozen=True, slots=True)
class _Match:
    """A place where the OCR found the text of a label."""

    label: int
    expected: complex
    found: complex


def find_placement(
    anchors: Sequence[AnchorDefinition],
    words: Sequence[RecognizedWord],
    size: tuple[int, int],
    min_anchors: int,
    positions: Sequence[tuple[float, float]],
) -> Placement | None:
    """None when the page does not fit, or when the labels found do not prove that it fits.

    positions are the places that will be read: the error is estimated there, because labels gathered
    in one corner say little about the opposite one.
    """
    side = max(size)
    agreed = _largest_agreement(_matches(anchors, words, size), side)
    while len(agreed) >= min_anchors:
        turn, shift = _fit(agreed)
        if not _is_plausible(turn):
            return None
        distances = [abs(turn * match.expected + shift - match.found) for match in agreed]
        if max(distances) <= _FINE_DISTANCE * side:
            places = [_in_pixels(position, size) for position in positions]
            proven = (
                _reach(agreed, places) <= _MAX_REACH * side
                and _position_error(agreed, distances, places, _MIN_NOISE * side)
                <= _MAX_POSITION_ERROR * side
            )
            return Placement(size, turn, shift) if proven else None
        agreed.pop(distances.index(max(distances)))
    return None


def _in_pixels(position: tuple[float, float], size: tuple[int, int]) -> complex:
    return complex(position[0] * size[0], position[1] * size[1])


def _matches(
    anchors: Sequence[AnchorDefinition], words: Sequence[RecognizedWord], size: tuple[int, int]
) -> list[_Match]:
    read = [(letters, word.box) for word in words if (letters := only_letters(word.text))]
    matches = []
    for index, anchor in enumerate(anchors):
        wanted = [letters for word in anchor.text.split() if (letters := only_letters(word))]
        centers = [
            _center([box for _, box in read[start : start + len(wanted)]])
            for start in range(len(read) - len(wanted) + 1)
            if [letters for letters, _ in read[start : start + len(wanted)]] == wanted
        ]
        if len(centers) <= _MAX_REPEATS:
            matches += [_Match(index, _in_pixels(anchor.at, size), center) for center in centers]
    return matches


def _center(boxes: Sequence[tuple[int, int, int, int]]) -> complex:
    left, top = min(box[0] for box in boxes), min(box[1] for box in boxes)
    right, bottom = max(box[0] + box[2] for box in boxes), max(box[1] + box[3] for box in boxes)
    return complex(left + right, top + bottom) / 2


def _largest_agreement(matches: Sequence[_Match], side: int) -> list[_Match]:
    """Each pair of labels suggests a placement. Wins the one that more labels agree with."""
    best: list[_Match] = []
    best_distance = math.inf
    for first, second in combinations(matches, 2):
        apart = second.expected - first.expected
        if first.label == second.label or abs(apart) < _MIN_PAIR_DISTANCE * side:
            continue
        turn = (second.found - first.found) / apart
        if not _is_plausible(turn):
            continue
        shift = first.found - turn * first.expected
        nearest: dict[int, tuple[float, _Match]] = {}
        for match in matches:
            distance = abs(turn * match.expected + shift - match.found)
            if distance <= _ROUGH_DISTANCE * side and (
                match.label not in nearest or distance < nearest[match.label][0]
            ):
                nearest[match.label] = (distance, match)
        total = sum(distance for distance, _ in nearest.values())
        if (len(nearest), -total) > (len(best), -best_distance):
            best, best_distance = [match for _, match in nearest.values()], total
    return best


def _is_plausible(turn: complex) -> bool:
    lowest, highest = _SCALES
    return lowest <= abs(turn) <= highest and abs(cmath.phase(turn)) <= _MAX_TILT


def _fit(matches: Sequence[_Match]) -> tuple[complex, complex]:
    """Least squares: the tilt with scale, and the shift."""
    expected = sum(match.expected for match in matches) / len(matches)
    found = sum(match.found for match in matches) / len(matches)
    turn = sum(
        (match.found - found) * (match.expected - expected).conjugate() for match in matches
    ) / _spread(matches, expected)
    return turn, found - turn * expected


def _spread(matches: Sequence[_Match], center: complex) -> float:
    return sum(abs(match.expected - center) ** 2 for match in matches)


def _reach(matches: Sequence[_Match], places: Sequence[complex]) -> float:
    """How far outside the area of the labels the farthest place is."""
    across = [match.expected.real for match in matches]
    down = [match.expected.imag for match in matches]
    return max(
        (
            max(
                min(across) - place.real,
                place.real - max(across),
                min(down) - place.imag,
                place.imag - max(down),
            )
            for place in places
        ),
        default=0.0,
    )


def _position_error(
    matches: Sequence[_Match], distances: Sequence[float], places: Sequence[complex], min_noise: float
) -> float:
    """Expected error, in pixels, at the place that is worst served by the labels found.

    Two labels always fit perfectly, so only the ones beyond them say how good the fit is.
    """
    noise = max(min_noise, math.sqrt(sum(distance**2 for distance in distances) / (len(matches) - 2)))
    center = sum(match.expected for match in matches) / len(matches)
    farthest = max((abs(place - center) for place in places), default=0.0)
    return noise * math.sqrt(1 / len(matches) + farthest**2 / _spread(matches, center))
