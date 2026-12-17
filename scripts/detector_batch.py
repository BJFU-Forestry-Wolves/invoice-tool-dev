"""Bit-exact RGB detector normalization for the pinned PaddleX transforms."""


def install_detector_batch(pre):
    import cv2
    import numpy as np

    normalize, transpose, batch = (pre[name] for name in ("Normalize", "ToCHW", "ToBatch"))

    def reference(imgs):
        return batch(imgs=transpose(imgs=normalize(imgs=imgs)))

    # Let the original transforms compute all possible byte-to-float conversions.
    # No duplicated mean, std or RGB permutation constants.
    ramp = np.arange(256, dtype=np.uint8)
    sample = np.repeat(ramp[:, None, None], 3, axis=2)
    table = reference([sample])[0]
    if table.shape != (1, 3, 256, 1) or table.dtype != np.float32:
        return False
    tables = [np.ascontiguousarray(channel) for channel in table[0]]

    def fused(imgs):
        if not imgs or not all(isinstance(x, np.ndarray) and x.dtype == np.uint8 and
                               x.ndim == 3 and x.shape[2] == 3 and x.shape == imgs[0].shape
                               and x.size for x in imgs):
            return reference(imgs)
        h, w, _ = imgs[0].shape
        out = np.empty((len(imgs), 3, h, w), dtype=np.float32)
        channel = np.empty((h, w), dtype=np.uint8)
        for i, image in enumerate(imgs):
            for c, lut in enumerate(tables):
                cv2.extractChannel(image, c, dst=channel)
                cv2.LUT(channel, lut, dst=out[i, c])
        return [out]

    # Check every input value with differing channel order before replacing anything.
    probe = np.stack((ramp, ramp[::-1], np.roll(ramp, 23)), axis=1).reshape(16, 16, 3)
    if reference([probe])[0].tobytes() != fused([probe])[0].tobytes():
        return False
    pre.update(Normalize=lambda imgs: imgs, ToCHW=lambda imgs: imgs, ToBatch=fused)
    return True
