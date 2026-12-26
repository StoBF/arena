---
description: Validate PNG streams consistently across the server advertising codecs.
applyTo: 'Server/app/services/sponsor_asset_storage.py,Server/app/services/sponsor_readiness.py'
---

Run the same bounded PNG validation before either Pillow or Qt normalization: envelope/CRC/APNG policy, a complete IDAT zlib stream including its Adler footer, exact bounded scanline lengths, and legal filter bytes including Adam7 passes. A native decoder may recover visible pixels from a truncated stream; successful decode or re-encoding alone does not establish a valid upload.

The installed Control Center Qt codec can decode and normalize PNGs in an isolated child without a QApplication, window, network request, or game project. Preserve the existing Pillow path and explicit decoder override, and probe readiness through the actual bounded decoding path rather than an import check. Classify decoder launch/timeouts as service failures, separately from invalid image bytes.

Persist uploads outside application/source directories, normally installation-root/data/sponsorship. Image tests need a fresh directory outside Server; its source-directory guard intentionally rejects pytest temp directories nested inside Server.
