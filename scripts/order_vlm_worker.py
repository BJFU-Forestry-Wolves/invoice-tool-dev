"""JSON-lines child process. Run only with the isolated local CUDA interpreter."""
import json
import os
import sys
import time

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")


def send(data):
    print(json.dumps(data), flush=True)


def main():
    start = time.perf_counter()
    # Process-wide lock for simultaneous offline evaluators on the same desktop.
    import tempfile
    import msvcrt
    gpu_lock = open(os.path.join(tempfile.gettempdir(), "invoice-order-vlm.lock"), "a+b")
    gpu_lock.seek(0)
    msvcrt.locking(gpu_lock.fileno(), msvcrt.LK_NBLCK, 1)
    import torch
    from PIL import Image, ImageOps
    from transformers import AutoProcessor, Qwen3VLForConditionalGeneration
    processor = AutoProcessor.from_pretrained(sys.argv[1], local_files_only=True)
    model = Qwen3VLForConditionalGeneration.from_pretrained(
        sys.argv[1], dtype=torch.float16, local_files_only=True, use_safetensors=True
    ).to("cuda:0").eval()
    torch.cuda.synchronize()
    send({"cold_s": time.perf_counter()-start})
    for line in sys.stdin:
        try:
            start = time.perf_counter()
            req = json.loads(line)
            with Image.open(req["image"]) as src:
                image = ImageOps.exif_transpose(src).convert("RGB")
            image.thumbnail((640, 896))
            messages = [{"role": "user", "content": [
                {"type": "image", "image": image}, {"type": "text", "text": req["prompt"]}]}]
            text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
            inputs = processor(text=[text], images=[image], return_tensors="pt").to("cuda:0")
            with torch.inference_mode():
                ids = model.generate(**inputs, max_new_tokens=192, do_sample=False, temperature=None,
                                     top_k=None, top_p=None)
            answer = processor.batch_decode(ids[:, inputs.input_ids.shape[1]:], skip_special_tokens=True)[0]
            del inputs, ids
            torch.cuda.synchronize()
            if answer.strip().startswith("```json"):
                answer = answer.strip()[7:].removesuffix("```")
            send({"choices": json.loads(answer), "seconds": time.perf_counter()-start,
                  "peak_reserved_mib": torch.cuda.max_memory_reserved()/1048576})
        except Exception as exc:
            send({"error": type(exc).__name__, "seconds": time.perf_counter()-start,
                  "peak_reserved_mib": torch.cuda.max_memory_reserved()/1048576})


if __name__ == "__main__":
    main()
