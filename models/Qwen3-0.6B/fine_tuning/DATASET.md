# ChartFinanceMT5 supervised fine-tuning dataset

The dataset uses completed broker bars to teach three tasks supported by ChartFinance research workflows.

| Task | Train | Validation | Test | Total |
| --- | ---: | ---: | ---: | ---: |
| Market-brief evidence selection | 424 | 92 | 144 | 660 |
| Price Action Signals interpretation | 50 | 6 | 18 | 74 |
| Smart Zones interpretation | 18 | 4 | 6 | 28 |
| **Total** | **492** | **102** | **168** | **762** |

Start with the split files under [tokenized_v1](tokenized_v1). Each task has its own train, validation, and test JSONL. For a joint run, load all three files for each split under the same dataset split key. For a market-brief-only run, use the market_brief_sft files. [Hugging Face TRL SFT data formats](https://huggingface.co/docs/trl/sft_trainer)

## Files

| Location | Contents |
| --- | --- |
| [dataset_v1/market_brief_sft](dataset_v1/market_brief_sft) | English and Persian conversational prompt/completion rows for the existing ChartFinance evidence-ID contract |
| [dataset_v1/price_action_sft](dataset_v1/price_action_sft) | Prompt/completion rows interpreting replayed indicator alerts |
| [smart_zones_v1](smart_zones_v1) | Smart Zones prompt/completion splits, as-of plot observations, alert export, and replay manifest |
| [dataset_v1/normalized](dataset_v1/normalized) | Validated candles, raw line references, nominal close times, and timestamp gaps |
| [raw](raw) | Original MT5 feed records, broker instrument metadata, recorded event fields, and source manifests |
| [recorded_signals_reference.jsonl](dataset_v1/recorded_signals_reference.jsonl) | Two persisted Price Action Signals events, with source revision, UTC alignment, and recording delay |
| [rendered_market_briefs.jsonl](dataset_v1/rendered_market_briefs.jsonl) | Evidence selections rendered with the application in both languages |
| [verification.json](verification.json) | Checks executed on source hashes, bar availability, labels, splits, and replay consistency |
| [tokenized_v1/manifest.json](tokenized_v1/manifest.json) | Qwen tokenizer hashes, per-split maximum length, supervised token counts, and file hashes |

## Market data and timing

The capture contains 18,688 native MT5 M5, M15, and H1 bid-based bars for XAUUSD and EURUSD from MetaQuotes-Demo. The request covered November 2 through December 3, 2026 UTC. The last closed candle in the XAUUSD snapshot was December 3 at 21:00 UTC. EURUSD reached the capture cutoff at 23:00 UTC. Instrument identities, base and quote currencies, price precision, and field units are preserved in the source capture manifest. [MT5 capture manifest](raw/mt5_20261102_20261203T230000Z/manifest.json) · [MQL5 rates API](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py)

The project configured a +02:00 broker clock for the captured period. Current tick samples agreed with that offset. The two recorded alert timestamps were two and four seconds after their corresponding normalized candle closes. Historical candles use nominal close as the replay availability boundary. The broker provides a current-vintage history, so historical per-bar publication time and correction history are unknown. The revision value in normalized data is a replay-local placeholder.

All accepted bars passed basic price, volume, timestamp and duplicate checks. Complete groups of M5 bars agreed with native M15 and H1 OHLC and tick volume. Two XAUUSD H1 bars lacked a complete M5 group and retain native values. The data contains 81 gap intervals across six feeds, including intervals shared across timeframes. Gap causes are unclassified. Every bar reports zero real volume, and tick volume is broker activity. [Coverage and reconciliation](dataset_v1/manifest.json) · [Gap records](dataset_v1/normalized/timestamp_gaps.jsonl)

Training decisions start November 16 UTC, validation starts November 27 UTC, and the held-out test starts December 1 UTC. All examples for a decision and all instruments on the same UTC date stay together. Earlier candles can be used for indicator warmup across split boundaries. Supervision uses data through the decision close and has no future outcome interval.

## Indicator and label scope

- **Market brief** uses the application's closed-bar snapshot, exact prompt, and report renderer. The bounded replays insert Markov Support & Resistance evidence on M5 and M15 and Markov Trend Channel evidence on M5. The targets are deterministic selections from the approved observed and estimated evidence IDs. There are 330 decision anchors, each available in English and Persian.
- **Price Action Signals** uses the same Python source hash as the attached XAUUSD M15 revision. A causal replay of the captured M15 stream produced 119 alerts, including warmup-period observations. There are 74 alerts in the SFT period. The auxiliary target explains a limit setup or OHLC-simulated entry. The two actual queued signals are retained in the reference export. A queue record does not establish a broker fill.
- **Smart Zones** uses the attached Pine source with defaults on 28 individually replayed XAUUSD M15 anchors. Every sample uses closed native H1 context and captures the last-anchor plots. The indicator exposed support at 22 of those anchors and resistance at 27. There were zero confirmed entries within the sampled anchors. Production alert extraction matched on one test anchor with no alert. [Smart Zones replay manifest](smart_zones_v1/manifest.json)

The three tasks have rule-generated targets suitable for a local SFT pilot. No human-reviewed market-brief labels were available in the workspace. The audit verifies dataset structure and causal replay behavior. Model quality, live trading performance, and historical quote-receipt provenance remain unmeasured. This bounded pilot covers the two instruments and the timeframes listed above.

## Reproduce from the captured inputs

Run commands from the Qwen3-0.6B model directory. The scripts use the existing ChartFinance Python environment and its installed Node dependencies for Smart Zones. They read the bundled ChartFinance indicator source and reuse the MT5 captures. Published versions are immutable. The core and Smart Zones preparation scripts accept a new output directory name for comparison runs. Tokenization uses the local model files and the Python environment that already has Transformers.

The exported tensors use the local Qwen3 chat template with thinking disabled. The labels mask all prompt tokens with -100. Only the assistant JSON reply and final end-of-turn token contribute to the loss. Tokenization preserves full sequences. Set an SFT maximum length at or above the largest max_length for the chosen task files, as recorded in the tokenization manifest. Keep the test split out of fitting and selection.

Acquisition and preparation entry points are [collect_mt5.py](collect_mt5.py), [collect_metadata.py](collect_metadata.py), [prepare_dataset.py](prepare_dataset.py), [prepare_smart_zones.py](prepare_smart_zones.py), [verify_dataset.py](verify_dataset.py), and [tokenize_dataset.py](tokenize_dataset.py).
