# Third-party notices (model weights)

These model weights ship inside the published vigil inference images (`/app/THIRD_PARTY_NOTICES.md`, `/app/licenses/`). The vigil code itself is MIT (root `LICENSE`); the weights remain under their own licences below.

## Text moderation: multilingual-toxic-xlm-roberta

- Model: `unitary/multilingual-toxic-xlm-roberta` - https://huggingface.co/unitary/multilingual-toxic-xlm-roberta
- Pinned revision: `4ad6f5c104d9ce813a1a2f33cac0c5b579ef6ee5`
- Licence: Apache License 2.0 (Hub licence tag `apache-2.0`), full text in `licenses/Apache-2.0.txt`
- Copyright: no copyright line is stated on the model card; authored by the Unitary team (card citation: Hanu, Laura and Unitary team, "Detoxify").
- Base model: `FacebookAI/xlm-roberta-base` - https://huggingface.co/FacebookAI/xlm-roberta-base, MIT licence (Hub licence tag `mit`). The Hub repo has no LICENSE file; the MIT text in `licenses/MIT-xlm-roberta-base.txt` is the one from the model's source repository, facebookresearch/fairseq: "Copyright (c) Facebook, Inc. and its affiliates."
- Changes made by vigil: the checkpoint is exported to ONNX and dynamically quantized to int8 (`inference/text/scripts/fetch_model.py`); the tokenizer is used unchanged. The weights are therefore a modified version of the original.

## Image moderation: nsfw_image_detection (ONNX)

- Model: `onnx-community/nsfw_image_detection-ONNX` - https://huggingface.co/onnx-community/nsfw_image_detection-ONNX
- Pinned revision: `1ceb3c7fe1e9f3f2507e6df577437f23a9149fd5`
- Licence: the ONNX repo declares no licence; it is an ONNX conversion of the model below and is treated as carrying the same licence, Apache License 2.0 (`licenses/Apache-2.0.txt`).
- Upstream model: `Falconsai/nsfw_image_detection` - https://huggingface.co/Falconsai/nsfw_image_detection, Apache-2.0 (Hub licence tag `apache-2.0`); no copyright line is stated on the model card.
- Base model of the upstream: `google/vit-base-patch16-224-in21k` - https://huggingface.co/google/vit-base-patch16-224-in21k, Apache-2.0 (Hub licence tag `apache-2.0`).
- Changes made by vigil: none to the weights. The quantized ONNX file (`onnx/model_quantized.onnx`) is used exactly as published by onnx-community; the conversion and quantization were done by that project.

Apache-2.0 requires that recipients receive a copy of the licence, that attribution notices are kept and that changes are stated; this file and `licenses/` do that. No NOTICE file is published by any of these repositories.
