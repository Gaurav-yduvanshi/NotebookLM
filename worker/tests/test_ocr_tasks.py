from __future__ import annotations

import io
import json
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from worker.ingestion.models import Block
from worker.ingestion.ocr.markdown_blocks import markdown_to_blocks
from worker.tasks.ocr_tasks import _paddle_blocks, _tesseract_blocks, ocr_page_batch


def _png_bytes() -> bytes:
    image = Image.new("RGB", (200, 100), "white")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_ocr_task_runs_on_dedicated_queue() -> None:
    assert ocr_page_batch.queue == "ingest_ocr_gpu"


def test_markdown_to_blocks_preserves_headings_lists_tables_and_math() -> None:
    md = """```markdown
# Clustering

- Grouping of data points
- Can be in higher dimensions

## K-means clustering

Unsupervised learning algorithm used to partition a dataset.

| Point | Cluster |
|---|---|
| x1 | C1 |
| x2 | C2 |

$$
J = \\sum_{i=1}^n \\|x_i - M_{c_i}\\|^2
$$
```"""
    blocks = markdown_to_blocks(md, page=1)
    assert [b.kind for b in blocks] == [
        "heading",
        "list",
        "heading",
        "paragraph",
        "table",
        "paragraph",
    ]
    assert blocks[0].heading_path == ["Clustering"]
    assert blocks[1].heading_path == ["Clustering"]
    assert blocks[2].heading_path == ["Clustering", "K-means clustering"]
    assert blocks[3].heading_path == ["Clustering", "K-means clustering"]
    assert "| x1 | C1 |" in blocks[4].text
    assert "\\sum_{i=1}^n" in blocks[5].text

    # Monotonic vertical bboxes across the page
    y0s = [b.bbox[1] for b in blocks if b.bbox is not None]
    assert y0s == sorted(y0s)
    assert len(set(y0s)) == len(y0s)


def test_markdown_to_blocks_returns_empty_for_blank_page() -> None:
    assert markdown_to_blocks("[BLANK_PAGE]", page=1) == []
    assert markdown_to_blocks("   \n\n  ", page=2) == []


def test_markdown_to_blocks_collapses_degenerate_repetition_loops() -> None:
    repeated = "\n".join(
        [
            "# Example",
            "Merge (1,2)",
            "$d_{(1,2),3} = 3$",
            "$d_{(1,2),4} = 9$",
            "$d_{(1,2),3} = 3$",
            "$d_{(1,2),4} = 9$",
            "$d_{(1,2),3} = 3$",
            "$d_{(1,2),4} = 9$",
            "$d_{(1,2),3} = 3$",
            "$d_{(1,2),4} = 9$",
        ]
    )
    blocks = markdown_to_blocks(repeated, page=4)
    joined = "\n".join(b.text for b in blocks)
    assert joined.count("$d_{(1,2),3} = 3$") == 1
    assert joined.count("$d_{(1,2),4} = 9$") == 1


def test_ocr_task_prefers_vlm_transcription_when_enabled() -> None:
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": io.BytesIO(_png_bytes())}
    mock_redis = MagicMock()
    vlm_blocks = [
        Block(
            text="Clustering",
            kind="heading",
            heading_path=["Clustering"],
            page=1,
            bbox=(0.04, 0.04, 0.96, 0.2),
        ),
        Block(
            text="Grouping of data points.",
            kind="paragraph",
            heading_path=["Clustering"],
            page=1,
            bbox=(0.04, 0.2, 0.96, 0.96),
        ),
    ]

    with patch("worker.tasks.ocr_tasks.boto3.client", return_value=mock_s3), \
         patch("worker.tasks.ocr_tasks._vlm_ocr_enabled", return_value=True), \
         patch("worker.tasks.ocr_tasks._vlm_blocks", return_value=vlm_blocks) as mock_vlm, \
         patch("worker.tasks.ocr_tasks._paddle_blocks") as mock_paddle, \
         patch("worker.tasks.ocr_tasks._tesseract_blocks") as mock_tess, \
         patch("worker.tasks.ocr_tasks.get_redis_client", return_value=mock_redis):
        scratch_key = ocr_page_batch.run(
            "source-vlm",
            0,
            [1],
            ["ocr-pages/source-vlm/0/page-1.png"],
        )

    assert scratch_key == "scratch:source-vlm:ocr:0"
    mock_vlm.assert_called_once()
    mock_paddle.assert_not_called()
    mock_tess.assert_not_called()
    saved = json.loads(mock_redis.set.call_args.args[1])
    assert [b["text"] for b in saved] == ["Clustering", "Grouping of data points."]


def test_ocr_task_falls_back_from_vlm_to_paddle_and_stores_blocks() -> None:
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": io.BytesIO(_png_bytes())}
    mock_redis = MagicMock()
    expected_blocks = [
        Block(
            text="Scanned page text",
            kind="paragraph",
            page=2,
            bbox=(0.1, 0.2, 0.8, 0.3),
        )
    ]

    with patch("worker.tasks.ocr_tasks.boto3.client", return_value=mock_s3), \
         patch("worker.tasks.ocr_tasks._vlm_ocr_enabled", return_value=True), \
         patch("worker.tasks.ocr_tasks._vlm_blocks", side_effect=RuntimeError("VLM timeout")), \
         patch("worker.tasks.ocr_tasks._paddle_blocks", return_value=expected_blocks), \
         patch("worker.tasks.ocr_tasks.get_redis_client", return_value=mock_redis):
        scratch_key = ocr_page_batch.run(
            "source-1",
            3,
            [2],
            ["ocr-pages/source-1/3/2.png"],
        )

    assert scratch_key == "scratch:source-1:ocr:3"
    mock_s3.get_object.assert_called_once_with(
        Bucket="notebook-scratch",
        Key="ocr-pages/source-1/3/2.png",
    )
    mock_redis.set.assert_called_once_with(
        scratch_key,
        json.dumps([block.to_dict() for block in expected_blocks]),
        ex=86400,
    )


def test_ocr_task_falls_back_to_tesseract_when_paddle_fails() -> None:
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": io.BytesIO(_png_bytes())}
    mock_redis = MagicMock()
    fallback_blocks = [Block(text="recognized", kind="paragraph", page=1)]

    with patch("worker.tasks.ocr_tasks.boto3.client", return_value=mock_s3), \
         patch("worker.tasks.ocr_tasks._vlm_ocr_enabled", return_value=False), \
         patch("worker.tasks.ocr_tasks._paddle_blocks", side_effect=RuntimeError("Paddle unavailable")), \
         patch("worker.tasks.ocr_tasks._tesseract_blocks", return_value=fallback_blocks) as tesseract, \
         patch("worker.tasks.ocr_tasks.get_redis_client", return_value=mock_redis):
        ocr_page_batch.run("source-1", 0, [1], ["page.png"])

    tesseract.assert_called_once()
    assert json.loads(mock_redis.set.call_args.args[1])[0]["text"] == "recognized"


def test_ocr_task_falls_back_when_paddle_returns_no_text() -> None:
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": io.BytesIO(_png_bytes())}
    mock_redis = MagicMock()

    with patch("worker.tasks.ocr_tasks.boto3.client", return_value=mock_s3), \
         patch("worker.tasks.ocr_tasks._vlm_ocr_enabled", return_value=False), \
         patch("worker.tasks.ocr_tasks._paddle_blocks", return_value=[]), \
         patch(
             "worker.tasks.ocr_tasks._tesseract_blocks",
             return_value=[Block(text="recognized", kind="paragraph", page=1)],
         ) as tesseract, \
         patch("worker.tasks.ocr_tasks.get_redis_client", return_value=mock_redis):
        ocr_page_batch.run("source-1", 0, [1], ["page.png"])

    tesseract.assert_called_once()
    assert json.loads(mock_redis.set.call_args.args[1])[0]["text"] == "recognized"


def test_tesseract_blocks_uses_eng_default_filters_noise_and_groups_paragraphs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_image_to_data(image: Image.Image, *, lang: str, output_type: object) -> dict[str, list]:
        captured["lang"] = lang
        return {
            "text": ["Clustering", "groups", "data", "noise", "K-means", "method"],
            "conf": ["92", "88", "90", "15", "95", "85"],
            "left": [10, 90, 10, 50, 10, 80],
            "top": [10, 12, 30, 40, 80, 82],
            "width": [70, 50, 40, 20, 60, 55],
            "height": [14, 14, 14, 10, 16, 16],
            "block_num": [1, 1, 1, 1, 2, 2],
            "par_num": [1, 1, 1, 1, 1, 1],
            "line_num": [1, 1, 2, 2, 1, 1],
        }

    fake_pytesseract = SimpleNamespace(
        image_to_data=fake_image_to_data,
        Output=SimpleNamespace(DICT="dict"),
    )
    monkeypatch.delenv("TESSERACT_LANG", raising=False)
    monkeypatch.delenv("TESSERACT_MIN_CONFIDENCE", raising=False)
    monkeypatch.setitem(sys.modules, "pytesseract", fake_pytesseract)

    blocks = _tesseract_blocks(Image.new("RGB", (200, 100), "white"), page=1)

    assert captured["lang"] == "eng"
    assert len(blocks) == 2
    assert blocks[0].text == "Clustering groups data"
    assert blocks[1].text == "K-means method"
    assert blocks[0].bbox == (10 / 200, 10 / 100, 140 / 200, 44 / 100)


def test_paddle_blocks_retries_cpu_when_gpu_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[bool, bool | None, bool | None]] = []

    class _FakePaddle:
        def __init__(self, should_fail: bool) -> None:
            self.should_fail = should_fail

        def ocr(self, img_array: object, cls: bool = True) -> list:
            if self.should_fail:
                raise RuntimeError("Cannot load cudnn shared library")
            return [
                [
                    [[[10, 10], [80, 10], [80, 25], [10, 25]], ("K-means", 0.95)],
                    [[[85, 11], [160, 11], [160, 25], [85, 25]], ("clustering", 0.92)],
                ]
            ]

    def fake_get_paddle_ocr(
        use_gpu: bool,
        *,
        lang: str | None = None,
        enable_mkldnn: bool | None = None,
        ir_optim: bool | None = None,
    ) -> _FakePaddle:
        calls.append((use_gpu, enable_mkldnn, ir_optim))
        return _FakePaddle(should_fail=use_gpu)

    monkeypatch.setattr("worker.tasks.ocr_tasks._get_paddle_ocr", fake_get_paddle_ocr)

    blocks = _paddle_blocks(Image.new("RGB", (200, 100), "white"), page=1, use_gpu=True)

    assert calls == [(True, None, None), (False, False, False)]
    assert len(blocks) == 1
    assert blocks[0].text == "K-means clustering"


def test_ocr_task_rejects_mismatched_page_and_image_lists() -> None:
    with patch("worker.tasks.ocr_tasks.boto3.client") as s3_client, \
         pytest.raises(ValueError, match="same length"):
        ocr_page_batch.run("source-1", 0, [1, 2], ["page.png"])
    s3_client.assert_not_called()


def test_ocr_task_image_mode_uses_visual_prompt_and_non_empty_fallback() -> None:
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": io.BytesIO(_png_bytes())}
    mock_redis = MagicMock()

    visual_blocks = [
        Block(
            text="Visual Summary",
            kind="heading",
            heading_path=["Visual Summary"],
            page=1,
            bbox=(0.04, 0.04, 0.96, 0.25),
        ),
        Block(
            text="A flowchart linking client uploads to MinIO.",
            kind="paragraph",
            heading_path=["Visual Summary"],
            page=1,
            bbox=(0.04, 0.25, 0.96, 0.96),
        ),
    ]

    with patch("worker.tasks.ocr_tasks.boto3.client", return_value=mock_s3), \
         patch("worker.tasks.ocr_tasks._vlm_ocr_enabled", return_value=True), \
         patch("worker.tasks.ocr_tasks._vlm_blocks", return_value=visual_blocks) as mock_vlm, \
         patch("worker.tasks.ocr_tasks.get_redis_client", return_value=mock_redis):
        scratch_key = ocr_page_batch.run(
            "img-source-1",
            0,
            [1],
            ["ocr-pages/img-source-1/0/image-1.png"],
            task_mode="image",
        )

    assert scratch_key == "scratch:img-source-1:ocr:0"
    assert mock_vlm.call_args.kwargs == {"task_mode": "image"}
    saved = json.loads(mock_redis.set.call_args.args[1])
    assert len(saved) == 2

    # When OCR produces zero text on a standalone photo with VLM off, emit metadata block
    mock_s3.get_object.return_value = {"Body": io.BytesIO(_png_bytes())}
    with patch("worker.tasks.ocr_tasks.boto3.client", return_value=mock_s3), \
         patch("worker.tasks.ocr_tasks._vlm_ocr_enabled", return_value=False), \
         patch("worker.tasks.ocr_tasks._paddle_blocks", return_value=[]), \
         patch("worker.tasks.ocr_tasks._tesseract_blocks", return_value=[]), \
         patch("worker.tasks.ocr_tasks.get_redis_client", return_value=mock_redis):
        ocr_page_batch.run(
            "img-source-2",
            0,
            [1],
            ["ocr-pages/img-source-2/0/image-1.png"],
            task_mode="image",
        )

    fallback_saved = json.loads(mock_redis.set.call_args.args[1])
    assert len(fallback_saved) == 1
    assert "Uploaded image file" in fallback_saved[0]["text"]

