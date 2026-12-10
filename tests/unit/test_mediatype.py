import pytest

from openphonebackup.core.mediatype import sniff, split_ext

SAMPLES = [
    (b"\xff\xd8\xff\xe0\x00\x10JFIF", "jpg", "image"),
    (b"\x89PNG\r\n\x1a\n", "png", "image"),
    (b"GIF89a", "gif", "image"),
    (b"RIFF\x24\x00\x00\x00WEBPVP8 ", "webp", "image"),
    (b"RIFF\x24\x00\x00\x00WAVEfmt ", "wav", "audio"),
    (b"RIFF\x24\x00\x00\x00AVI LIST", "avi", "video"),
    (b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00", "heic", "image"),
    (b"\x00\x00\x00\x18ftypmif1\x00\x00\x00\x00", "heic", "image"),
    (b"\x00\x00\x00\x18ftyphevc\x00\x00\x00\x00", "heic", "image"),
    (b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00", "avif", "image"),
    (b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00", "mov", "video"),
    (b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00", "mp4", "video"),
    (b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00", "mp4", "video"),
    (b"\x00\x00\x00\x18ftyp3gp4\x00\x00\x00\x00", "3gp", "video"),
    (b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00", "m4a", "audio"),
    (b"\x1a\x45\xdf\xa3\x01\x00\x00\x00matroska", "mkv", "video"),
    (b"\x1a\x45\xdf\xa3\x01\x00\x00\x00webm", "webm", "video"),
    (b"OggS\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00OpusHead", "opus", "audio"),
    (b"OggS\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00\x01vorbis", "ogg", "audio"),
    (b"#!AMR\n", "amr", "audio"),
    (b"fLaC\x00\x00\x00\x22", "flac", "audio"),
    (b"ID3\x03\x00\x00\x00", "mp3", "audio"),
    (b"\xff\xfb\x90\x64\x00", "mp3", "audio"),
    (b"II*\x00\x08\x00\x00\x00", "tif", "image"),
    (b"MM\x00*\x00\x00\x00\x08", "tif", "image"),
    (b"BM\x36\x00\x0c\x00\x00\x00\x00\x00\x36\x00\x00\x00\x28\x00\x00\x00", "bmp", "image"),
]


@pytest.mark.parametrize("head,ext,kind", SAMPLES)
def test_sniff(head, ext, kind):
    found = sniff(head + b"\x00" * 32)
    assert found is not None
    assert (found.ext, found.media_type) == (ext, kind)


@pytest.mark.parametrize("head", [b"", b"%PDF-1.4", b"PK\x03\x04", b"hello world", b"BMxyz",
                                  b"\x00\x00\x00\x18ftypzzzz"])
def test_sniff_unknown(head):
    assert sniff(head) is None


def test_split_ext():
    assert split_ext("IMG_1.JPG") == ("IMG_1", "jpg")
    assert split_ext("archive.tar.gz") == ("archive.tar", "gz")
    assert split_ext(".nomedia") == (".nomedia", "")
    assert split_ext("noext") == ("noext", "")
    assert split_ext("trailing.") == ("trailing.", "")
