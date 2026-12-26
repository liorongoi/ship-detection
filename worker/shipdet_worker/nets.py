"""The neural network behind the three Skylight ship detectors.

All three share one design: a Swin V2 Base backbone, a feature pyramid and a
Faster R-CNN head. This is a self-contained PyTorch version that produces the
same numbers as the original (tools/compare_with_reference.py), without the
training framework and its cloud libraries. The structure and constants follow
https://github.com/allenai/rslearn, Apache License 2.0; see NOTICE.
"""

from __future__ import annotations

from collections import OrderedDict

import torch
from torch import Tensor, nn
from torchvision.models import swin_v2_b
from torchvision.models.detection.anchor_utils import AnchorGenerator
from torchvision.models.detection.faster_rcnn import FastRCNNPredictor, TwoMLPHead
from torchvision.models.detection.image_list import ImageList
from torchvision.models.detection.roi_heads import RoIHeads
from torchvision.models.detection.rpn import RegionProposalNetwork, RPNHead
from torchvision.ops import FeaturePyramidNetwork, MultiScaleRoIAlign

BACKBONE_CHANNELS = (128, 256, 512, 1024)
BACKBONE_LAYERS = (1, 3, 5, 7)
ANCHOR_SIZES = ((32,), (64,), (128,), (256,))
LEVELS = [f"feat{i}" for i in range(4)]


def swin_features(channels: int) -> nn.Sequential:
    """Swin V2 Base without its classification head."""
    features = swin_v2_b(weights=None).features
    if channels != 3:
        features[0][0] = nn.Conv2d(channels, BACKBONE_CHANNELS[0], kernel_size=4, stride=4)
    return features


class ShipNet(nn.Module):
    """Finds ships in a batch of tiles.

    `dates` is how many images of the same place are stacked in the input:
    Sentinel-1 uses two (the image and an earlier one), the others one.
    """

    def __init__(self, channels: int, dates: int = 1, fpn_channels: int = 128) -> None:
        super().__init__()
        self.channels = channels
        self.dates = dates
        self.backbone = swin_features(channels)
        self.fpn = FeaturePyramidNetwork([c * dates for c in BACKBONE_CHANNELS], fpn_channels)
        self.rpn, self.roi_heads = self.light_part(fpn_channels)

    @staticmethod
    def light_part(fpn_channels: int) -> tuple[RegionProposalNetwork, RoIHeads]:
        """The two networks that point at ships in the feature maps."""
        ratios = ((0.5, 1.0, 2.0),) * len(ANCHOR_SIZES)
        anchors = AnchorGenerator(ANCHOR_SIZES, ratios)
        top_n = {"training": 2000, "testing": 2000}
        rpn = RegionProposalNetwork(
            anchors,
            RPNHead(fpn_channels, anchors.num_anchors_per_location()[0]),
            fg_iou_thresh=0.7,
            bg_iou_thresh=0.3,
            batch_size_per_image=256,
            positive_fraction=0.5,
            pre_nms_top_n=top_n,
            post_nms_top_n=top_n,
            nms_thresh=0.7,
        )
        pool = MultiScaleRoIAlign(featmap_names=LEVELS, output_size=7, sampling_ratio=2)
        roi_heads = RoIHeads(
            pool,
            TwoMLPHead(fpn_channels * 7 * 7, 1024),
            FastRCNNPredictor(1024, 2),
            fg_iou_thresh=0.5,
            bg_iou_thresh=0.5,
            batch_size_per_image=512,
            positive_fraction=0.25,
            bbox_reg_weights=None,
            score_thresh=0.05,
            nms_thresh=0.5,
            detections_per_img=100,
        )
        return rpn, roi_heads

    def _backbone(self, x: Tensor) -> list[Tensor]:
        maps = []
        for i, layer in enumerate(self.backbone):
            x = layer(x)
            if i in BACKBONE_LAYERS:
                maps.append(x.permute(0, 3, 1, 2))
        return maps

    def views(self, tiles: Tensor) -> list[Tensor]:
        """The heaviest part: what the backbone sees, from fine to coarse."""
        batch, _, height, width = tiles.shape
        if height % 32 or width % 32:
            raise ValueError("tile sides must be multiples of 32")
        maps = self._backbone(tiles.reshape(batch * self.dates, self.channels, height, width))
        if self.dates > 1:
            # Put the features of the dates of one place side by side.
            maps = [m.reshape(batch, self.dates * m.shape[1], *m.shape[2:]) for m in maps]
        return maps

    def pyramid(self, maps: list[Tensor]) -> tuple[Tensor, ...]:
        """Joins the coarse maps with the fine ones."""
        return tuple(self.fpn(OrderedDict(zip(LEVELS, maps, strict=True))).values())

    def features(self, tiles: Tensor) -> tuple[Tensor, ...]:
        """The heavy part: feature maps of a batch, from fine to coarse."""
        return self.pyramid(self.views(tiles))

    def ships(self, tiles: Tensor, maps: tuple[Tensor, ...]) -> list[dict[str, Tensor]]:
        """The light part: ships from the feature maps."""
        features = OrderedDict(zip(LEVELS, maps, strict=True))
        images = ImageList(tiles, [tuple(tiles.shape[2:])] * len(tiles))
        proposals, _ = self.rpn(images, features)
        results, _ = self.roi_heads(features, proposals, images.image_sizes)
        return results

    def loss(self, tiles: Tensor, maps: tuple[Tensor, ...], wanted: list[dict]) -> Tensor:
        """How far the light part is from the `boxes` and `labels` that are wanted per tile."""
        features = OrderedDict(zip(LEVELS, maps, strict=True))
        images = ImageList(tiles, [tuple(tiles.shape[2:])] * len(tiles))
        proposals, first = self.rpn(images, features, wanted)
        _, second = self.roi_heads(features, proposals, images.image_sizes, wanted)
        return sum([*first.values(), *second.values()])

    def forward(self, tiles: Tensor) -> list[dict[str, Tensor]]:
        """Takes tiles shaped (batch, dates * channels, height, width).

        Height and width must be multiples of 32. Returns, per tile, `boxes`
        in pixels (x1, y1, x2, y2), `scores` and `labels`.
        """
        return self.ships(tiles, self.features(tiles))


class ShipClassifier(nn.Module):
    """Second look at a Landsat detection: ship or not a ship."""

    def __init__(self, channels: int = 7) -> None:
        super().__init__()
        self.backbone = swin_features(channels)
        self.output = nn.Linear(BACKBONE_CHANNELS[-1], 2)

    def forward(self, crops: Tensor) -> Tensor:
        """Returns the probability that each crop shows a ship."""
        features = self.backbone(crops).permute(0, 3, 1, 2)
        return torch.softmax(self.output(features.amax(dim=(2, 3))), dim=1)[:, 0]
