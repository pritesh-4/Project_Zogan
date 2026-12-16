"""Synthetic weather corruptions and the robustness benchmark (no model, no network)."""

import json

import cv2
import numpy as np
import pytest

from zogan import config
from zogan.ai import weather
from zogan.ai import weather_benchmark as wb
from zogan.ai.visibility import measure

IMG = cv2.imread("tests/fixtures/elephant.jpg")


@pytest.mark.parametrize("kind", list(weather.CORRUPTIONS))
def test_corruptions_are_deterministic_and_keep_shape(kind):
    a = weather.apply(IMG, kind, 3, seed=7)
    assert a.shape == IMG.shape and a.dtype == np.uint8
    assert np.array_equal(a, weather.apply(IMG, kind, 3, seed=7))
    assert not np.array_equal(a, IMG)


@pytest.mark.parametrize(
    "kind,metric,falls",
    [
        ("fog", "contrast", True),
        ("haze_dust", "contrast", True),
        ("defocus", "sharpness", True),
        ("motion_blur", "sharpness", True),
        ("low_light", "brightness", True),
        ("snow", "brightness", False),
    ],
)
def test_severity_moves_the_metric_it_should(kind, metric, falls):
    values = [getattr(measure(weather.apply(IMG, kind, s))[0], metric) for s in weather.SEVERITIES]
    ordered = values == sorted(values, reverse=falls)
    assert ordered, f"{kind}: {metric} {values}"


def test_bad_input_is_refused():
    with pytest.raises(ValueError):
        weather.apply(IMG, "volcano", 3)
    with pytest.raises(ValueError):
        weather.apply(IMG, "fog", 9)


def test_iou_and_greedy_matching():
    assert wb.iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0
    assert wb.iou((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0
    truth = [(0, 0, 10, 10), (50, 50, 60, 60)]
    preds = [(0.9, (1, 1, 10, 10)), (0.8, (0, 0, 9, 9)), (0.75, (100, 100, 110, 110))]
    assert wb.match(preds, truth) == (1, 2)  # one true box can be found only once


@pytest.fixture
def tiny_dataset(tmp_path):
    for split in ("test",):
        (tmp_path / "images" / split).mkdir(parents=True)
        (tmp_path / "labels" / split).mkdir(parents=True)
    small = cv2.resize(IMG, (300, 200))
    for i in range(2):
        cv2.imwrite(str(tmp_path / "images" / "test" / f"{i}.jpg"), small)
        (tmp_path / "labels" / "test" / f"{i}.txt").write_text("1 0.5 0.5 0.4 0.4\n0 0.1 0.1 0.1 0.1\n")
    data = tmp_path / "data.yaml"
    data.write_text("path: .\ntest: images/test\nnames: {0: buffalo, 1: elephant}\n")
    return data


def test_benchmark_end_to_end_with_a_fake_detector(tiny_dataset, tmp_path):
    images, class_id = wb.load_split(str(tiny_dataset), "test")
    assert len(images) == 2 and class_id == 1

    def predict(img):  # finds the elephant while the image keeps most of its contrast
        if measure(img)[0].contrast > 0.6 * measure(cv2.resize(IMG, (300, 200)))[0].contrast:
            return [(0.9, (90, 60, 210, 140))]
        return [(0.8, (0, 0, 20, 20))]  # a false box instead

    result = wb.run(images, class_id, predict, kinds=["haze_dust"], severities=[1, 3, 5])
    clean = next(r for r in result["rows"] if r["kind"] == "clean")
    worst = next(r for r in result["rows"] if r["kind"] == "haze_dust" and r["severity"] == 5)
    assert result["elephants"] == 2 and clean["found_pct"] == 100.0 and clean["false_per_100"] == 0.0
    assert worst["found_pct"] == 0.0 and worst["false_per_100"] == 100.0
    assert "VISIBILITY_CONTRAST_BLIND" in result["suggested_thresholds"]
    assert 0 < result["suggested_thresholds"]["VISIBILITY_CONTRAST_BLIND"] < 1

    assert "haze_dust" in wb.format_table(result)
    md = wb.to_markdown(result)
    assert "| haze_dust |" in md and "Severity 5" in md


def test_benchmark_cli_writes_json(tiny_dataset, tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "detector_predict", lambda weights: lambda img: [])
    out = tmp_path / "r.json"
    assert (
        wb.main(
            [
                "--weights",
                "x.pt",
                "--data",
                str(tiny_dataset),
                "--kinds",
                "fog",
                "--severities",
                "1,2",
                "--json",
                str(out),
            ]
        )
        == 0
    )
    data = json.loads(out.read_text())
    assert data["threshold"] == config.CONFIDENCE_THRESHOLD and len(data["rows"]) == 3
    assert wb.main(["--weights", "x.pt", "--data", str(tiny_dataset), "--kinds", "volcano"]) == 2
