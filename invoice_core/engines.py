"""Page engine adapter shared by offline hosts."""
from .contracts import EngineCapabilities, RecognitionResult
from .errors import CoreError


class PageEngine:
    actual_device = "cpu"
    fallback_reason = ""

    def recognize(self, request, context):
        from .extraction import recognize_document
        from .files import sha256_path

        context.checkpoint()
        if sha256_path(request.path) != request.digest:
            raise CoreError("SOURCE_CHANGED", "Source digest changed")
        self.begin(request)
        data = recognize_document(request.path, request.digest, context.report,
                                  request.force_ocr, self.read_page)
        context.checkpoint()
        return RecognitionResult(**data, engine=self.id, device=self.actual_device,
                                 fallback_reason=self.fallback_reason)

    def begin(self, request):
        pass

    def close(self):
        pass


class RapidOCRAdapter(PageEngine):
    id = "rapid"

    def capabilities(self):
        from importlib.util import find_spec
        ok = find_spec("rapidocr_onnxruntime") is not None
        return EngineCapabilities(self.id, ok, ("cpu",), "" if ok else "rapidocr_onnxruntime")

    def read_page(self, ref, index):
        from .rapid import rasterize
        return rasterize(ref, index)

    def close(self):
        from .rapid import model
        model.cache_clear()
