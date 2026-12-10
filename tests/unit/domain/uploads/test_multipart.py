"""Guarantees multipart part sizing and validation rules."""

from __future__ import annotations

import pytest
from ddf.domain.exceptions import InvalidStateError

from src.domain.uploads.exceptions import InvalidUploadPartsError
from src.domain.uploads.logic import calculate_expected_part_size, validate_part_numbers
from tests.support.factories.uploads import (
    DEFAULT_PART_SIZE,
    build_multipart_upload_session,
    build_single_upload_session,
)


def test_part_count_ceiling_division():
    session = build_multipart_upload_session(size_bytes=DEFAULT_PART_SIZE * 2 + 1)
    assert session.part_count == 3


def test_part_count_exact_multiple():
    session = build_multipart_upload_session(size_bytes=DEFAULT_PART_SIZE * 4)
    assert session.part_count == 4


def test_part_count_requires_multipart_plan():
    session = build_single_upload_session()
    with pytest.raises(InvalidStateError, match="no multipart plan"):
        _ = session.part_count


@pytest.mark.parametrize(
    ("size_bytes", "part_number", "expected"),
    [
        (DEFAULT_PART_SIZE * 3, 1, DEFAULT_PART_SIZE),
        (DEFAULT_PART_SIZE * 3, 2, DEFAULT_PART_SIZE),
        (DEFAULT_PART_SIZE * 3, 3, DEFAULT_PART_SIZE),
        (DEFAULT_PART_SIZE * 4, 4, DEFAULT_PART_SIZE),
        (DEFAULT_PART_SIZE * 2 + 1, 3, 1),
        (DEFAULT_PART_SIZE + 100, 2, 100),
    ],
)
def test_calculate_expected_part_size(size_bytes, part_number, expected):
    session = build_multipart_upload_session(size_bytes=size_bytes, part_size_bytes=DEFAULT_PART_SIZE)
    assert calculate_expected_part_size(session, part_number) == expected


def test_calculate_expected_part_size_non_multipart():
    session = build_single_upload_session()
    with pytest.raises(InvalidStateError, match="not multipart"):
        calculate_expected_part_size(session, 1)


def test_calculate_expected_part_size_invalid_part_number():
    session = build_multipart_upload_session(size_bytes=DEFAULT_PART_SIZE * 2)
    with pytest.raises(InvalidUploadPartsError):
        calculate_expected_part_size(session, 99)


def test_validate_part_numbers_success():
    session = build_multipart_upload_session(size_bytes=DEFAULT_PART_SIZE * 3)
    validate_part_numbers(session, (1, 2, 3))


def test_validate_part_numbers_empty_raises():
    session = build_multipart_upload_session()
    with pytest.raises(InvalidUploadPartsError):
        validate_part_numbers(session, ())


def test_validate_part_numbers_duplicates_raises():
    session = build_multipart_upload_session(size_bytes=DEFAULT_PART_SIZE * 3)
    with pytest.raises(InvalidUploadPartsError):
        validate_part_numbers(session, (1, 1, 2))


def test_validate_part_numbers_out_of_range_raises():
    session = build_multipart_upload_session(size_bytes=DEFAULT_PART_SIZE * 2)
    with pytest.raises(InvalidUploadPartsError):
        validate_part_numbers(session, (1, 3))


def test_validate_part_numbers_non_multipart_raises():
    session = build_single_upload_session()
    with pytest.raises(InvalidStateError, match="not multipart"):
        validate_part_numbers(session, (1,))
