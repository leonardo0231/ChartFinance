"""Encode the audited conversations with Qwen3 assistant-completion loss masks."""
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
from tempfile import mkdtemp

from transformers import AutoTokenizer, __version__ as transformers_version

HERE = Path(__file__).resolve().parent
MODEL = HERE.parent
DATASETS = {
    "market_brief_sft": HERE / "dataset_v1" / "market_brief_sft",
    "price_action_sft": HERE / "dataset_v1" / "price_action_sft",
    "smart_zones_sft": HERE / "smart_zones_v1",
}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def encode(tokenizer, row):
    prefix = tokenizer.apply_chat_template(
        row["prompt"], tokenize=False, add_generation_prompt=True, enable_thinking=False,
    )
    full = tokenizer.apply_chat_template(row["prompt"] + row["completion"], tokenize=False, enable_thinking=False)
    answer = row["completion"][0]["content"]
    expected_end = answer + tokenizer.eos_token + "\n"
    if full != prefix + expected_end:
        raise ValueError(f"Qwen chat template completion mismatch for {row['metadata']['id']}")
    prompt_ids = tokenizer.encode(prefix, add_special_tokens=False)
    input_ids = tokenizer.encode(full[:-1], add_special_tokens=False)
    if input_ids[:len(prompt_ids)] != prompt_ids or input_ids[-1] != tokenizer.eos_token_id:
        raise ValueError(f"Token boundary mismatch for {row['metadata']['id']}")
    completion = input_ids[len(prompt_ids):]
    if tokenizer.decode(completion[:-1], skip_special_tokens=False) != answer:
        raise ValueError(f"Completion did not decode to the supervised JSON for {row['metadata']['id']}")
    return {"input_ids": input_ids, "attention_mask": [1] * len(input_ids),
            "labels": [-100] * len(prompt_ids) + completion}, len(completion)


def main():
    target = HERE / "tokenized_v1"
    if target.exists():
        raise FileExistsError(f"Output already exists: {target}")
    stage = Path(mkdtemp(prefix="tokenize-stage-", dir=HERE))
    tokenizer = AutoTokenizer.from_pretrained(MODEL, local_files_only=True, trust_remote_code=False)
    manifest = {
        "schema_version": 1,
        "tokenizer_path": "local Qwen3-0.6B tokenizer",
        "transformers_version": transformers_version,
        "tokenizer_config_sha256": digest(MODEL / "tokenizer_config.json"),
        "tokenizer_sha256": digest(MODEL / "tokenizer.json"),
        "model_config_sha256": digest(MODEL / "config.json"),
        "prepare_source_sha256": digest(Path(__file__)),
        "chat_template": "Qwen3 with enable_thinking=False; train on response JSON and final EOS only",
        "labels_mask_value": -100,
        "truncation_applied": False,
        "splits": {},
    }
    for task, origin in DATASETS.items():
        (stage / task).mkdir()
        manifest["splits"][task] = {}
        for split in ("train", "validation", "test"):
            source = origin / f"{split}.jsonl"
            output = stage / task / source.name
            stats = Counter()
            max_length = 0
            with source.open(encoding="utf-8") as data, output.open("w", encoding="utf-8", newline="\n") as out:
                for line in data:
                    row = json.loads(line)
                    encoded, completion_length = encode(tokenizer, row)
                    length = len(encoded["input_ids"])
                    stats["rows"] += 1
                    stats["tokens"] += length
                    stats["supervised_tokens"] += completion_length
                    max_length = max(length, max_length)
                    out.write(json.dumps(encoded, separators=(",", ":")) + "\n")
            if not stats["rows"]:
                raise ValueError(f"No tokenized rows for {task}/{split}")
            manifest["splits"][task][split] = {
                **stats, "max_length": max_length, "source": source.relative_to(HERE).as_posix(),
                "source_sha256": digest(source), "tokenized_sha256": digest(output),
            }
            print(f"{task}/{split}: {stats['rows']} rows; longest sequence {max_length:,} tokens.", flush=True)
    (stage / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stage.rename(target)
    print(f"Published {target}", flush=True)


if __name__ == "__main__":
    main()
