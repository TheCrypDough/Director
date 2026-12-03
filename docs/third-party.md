# Bundled third-party notices

Director’s original source and production skills use the [PolyForm Noncommercial License 1.0.0](../LICENSE). Each third-party component and image retains its own license.

| Component | Purpose and license reference | Notices in native build |
| --- | --- | --- |
| Python / CPython | Bundled interpreter and standard library. [Python license and included third-party notices](https://docs.python.org/3/license.html) | The build places the interpreter installation’s `LICENSE.txt` or `LICENSE` under `third-party/python/`. |
| PyInstaller bootloader | Launches the packaged interpreter; [GPL with bootloader exception](https://pyinstaller.org/en/stable/license.html) | `pyinstaller-*.dist-info/licenses/COPYING.txt` records the exception and terms. The exception permits this application's independent license. |
| Tcl and Tk 8.6 | Native desktop launcher window. The upstream Tcl and Tk notices differ and are bundled separately. | `third-party/tcl/license.terms` and `third-party/tk/license.terms`. The checked-in [Tcl notice](../licenses/tcl/license.terms) and [Tk notice](../licenses/tk/license.terms) are identical to the official files for 8.6.12, 8.6.13 and 8.6.14. |
| OpenSSL 3 | Python TLS and cryptography. [OpenSSL license](https://openssl-library.org/source/license/) | `third-party/openssl/LICENSE.txt` carries the [upstream Apache 2.0 text](../licenses/openssl/LICENSE.txt) distributed with OpenSSL 3.0.13. |
| libmpdec 2.5.1 | Decimal arithmetic bundled with Python 3.11. | `third-party/libmpdec/COPYRIGHT.txt` carries the [BSD terms](../licenses/libmpdec/COPYRIGHT.txt) from the [vendored libmpdec header](https://github.com/python/cpython/blob/v3.11.9/Modules/_decimal/libmpdec/mpdecimal.h). |
| Windows C runtime, libffi and bzip2 | Native Python dependencies. | The CPython installer’s bundled license records Microsoft’s Distributable Code terms and the libffi and bzip2 notices. |
| SQLite | Embedded local catalog storage. | [SQLite public-domain dedication](https://www.sqlite.org/copyright.html). |
| Ubuntu system libraries | Libraries collected from the Ubuntu system, including X11, font and image dependencies used by Tk. | `third-party/linux/` carries the installed package copyright files and any referred-to Debian common licenses. `package-versions.tsv` records the exact binary and source packages and versions. |
| Certifi / Mozilla CA bundle | Public trust roots for verified HTTPS; [Certifi source and MPL 2.0 license](https://github.com/certifi/python-certifi) | `certifi-*.dist-info/licenses/` and the unmodified CA bundle accompany the frozen app. |
| ONNX Runtime 1.23.2 | CPU inference for offline image search. [ONNX Runtime MIT license](https://github.com/microsoft/onnxruntime/blob/v1.23.2/LICENSE) | `third-party/onnxruntime/LICENSE` and `ThirdPartyNotices.txt` come from the installed wheel. |
| Tokenizers 0.23.3 | Local text tokenization. [Tokenizers Apache 2.0 license](https://github.com/huggingface/tokenizers/blob/301277072263fb3830eb66eec7e47adadf76f1dc/LICENSE) | `third-party/tokenizers/LICENSE.txt`, `third-party/tokenizers/THIRD-PARTY-NOTICES.txt` and the wheel's `tokenizers-*.dist-info/sboms/`. |
| NumPy 2.2.6 | Image and embedding arrays. [NumPy BSD 3-Clause license](https://github.com/numpy/numpy/blob/v2.2.6/LICENSE.txt) | `numpy-*.dist-info/LICENSE.txt` includes the installed wheel's notices for any bundled math libraries and their runtime dependencies. |
| Pillow 13.0.0 | Local image decoding and resizing. [Pillow MIT-CMU license](https://github.com/python-pillow/Pillow/blob/13.0.0/LICENSE) | `pillow-*.dist-info/licenses/LICENSE` includes the installed wheel's notices for any bundled image codecs. |
| Instrument Serif | © 2022 The Instrument Serif Project Authors, [SIL Open Font License 1.1](../static/fonts/OFL.txt) | `static/fonts/OFL.txt` accompanies the bundled font. |

FFmpeg, cloud-provider clients, private knowledge collections and account credentials are not included in the native distribution. Their installation and use remain separate from this package. Additional runtime libraries collected from the build interpreter remain subject to the upstream notices accompanying that interpreter; use a standard, authorized Python installation when building a distributable app.

For Ubuntu source packages, use the `source_package` and `source_version` columns with `apt source <source_package>=<source_version>` or find that version in the [Ubuntu source package archive](https://launchpad.net/ubuntu/+source). The recorded Ubuntu package notices include licenses or references for the packaged system libraries.

The image-search runtimes bring the tested Windows x64 archive to approximately 50 MiB compressed. The optional model weights and tokenizer files are downloaded separately and occupy approximately 148 MiB on disk.

The pinned Xenova CLIP ViT-B/32 model card declares MIT and identifies OpenAI's CLIP ViT-B/32 as the base. The native notices carry the OpenAI MIT license in `third-party/clip/`. [Pinned model card](https://huggingface.co/Xenova/clip-vit-base-patch32/blob/6b7c523703ae26e39be4b03774966f8571c7f523/README.md) · [OpenAI CLIP license](../licenses/clip/LICENSE.txt)

The conversion targets Transformers.js, whose JavaScript code uses Apache 2.0. Director runs the model with the ONNX CPU runtime. [Transformers.js license](https://github.com/huggingface/transformers.js/blob/2ec882e739e4cb461f8d440d4d7394cbf5372429/LICENSE)
