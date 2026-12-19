# Market Brief Model Guide

ChartFinance calculates the market analysis. The language model turns a compact JSON snapshot of that analysis into a trader-readable brief covering the market regime, the strongest evidence, and the conditions worth monitoring. Use the Python backend to call the model from a prepared snapshot. Keep the report separate from the order and execution paths.

ChartFinance renders the market state and confirmation conditions from the calculated snapshot. It asks the model to select and order two or three grounded evidence sentences by ID and validates the selection before rendering it. The PowerShell example below probes the local gateway with a free-text output prompt.

## Model selection

| Role | Model ID | Why |
| --- | --- | --- |
| Primary | `openrouter/particle-ai/particle-1:free` | Produced concise, accurate English briefs in both JSON scenarios, with successful responses in about 6 seconds. One initial request returned HTTP 503 and succeeded on retry. |
| Fallback | `oc/deepseek-v4.1-flash-free` | Correctly explained conflicting trends and the exact confirmation rule in both scenarios. Responses took about 9–11 seconds. OpenCode gives this fallback a different upstream route. |
| Optional alternate | `openrouter/baidu/ernie-5.5-flash-preview:free` | Produced fluent, compact reports in about 9 seconds. It shares the OpenRouter route with the primary. |

The test used synthetic JSON snapshots. One had a 1-hour bounce inside a bearish 4-hour trend. The other had a stale price below support, a completed candle above it, an observed funding rate of zero, and missing open interest. These timings describe individual requests on the local gateway. Evaluate the output with representative ChartFinance snapshots before relying on it in the application.

## Prepare the input

Build the snapshot after the relevant ChartFinance calculation or closed-bar update. Include the symbol, UTC timestamp, relevant timeframes, and only the metrics needed for the brief. For each event, supply its status and the exact rule that determines confirmation. For each metric, carry its unit, measurement window, and freshness when those details affect interpretation. Represent missing values as JSON `null` with a status such as `unavailable`. Use numeric `0` for an observed zero.

When using [Markov Trend Channel](../examples/markov-trend-channel.md) or [Markov Support & Resistance](../examples/markov-zones.md), map the relevant calculated probabilities, sample counts, and timestamps into the snapshot. The schema in the example is for the brief request. The indicator exports have their own formats.

Pass `report_language` from the caller. Ask for three short paragraphs with roughly 90–130 words in English as an initial target. For other languages, prefer a similar reading length.

1. **Market state.** Lead with the dominant timeframe and any material conflict.
2. **Evidence.** Explain the two or three metrics that most affect the interpretation.
3. **What to watch.** Give the exact confirmation condition and mention any data gap that changes the interpretation.

## Call the local gateway

Use `POST http://localhost:20128/v1/chat/completions` with the gateway key in the `Authorization: Bearer` header. The key must be available as `CF_LLM_API_KEY` in the current PowerShell session. Keep it on the backend in the application. The model IDs in the table include the prefixes this gateway expects.

```powershell
$gateway = 'http://localhost:20128/v1'
$model = 'openrouter/particle-ai/particle-1:free'
if (-not $env:CF_LLM_API_KEY) { throw 'Set CF_LLM_API_KEY before running this example.' }

$snapshot = [ordered]@{
    report_language = 'English'
    instrument = 'BETA-USD (synthetic)'
    as_of_utc = '2026-11-29T14:20:00Z'
    trends = @{ '1h' = 'bearish'; '4h' = 'range-bound' }
    support = 50.0
    resistance = 53.2
    last_price = @{ value = 49.7; time_utc = '14:08'; status = 'stale' }
    latest_closed_15m = @{ close = 50.4; time_utc = '14:15'; volume_vs_20_candle_avg = 1.45 }
    support_break = @{ status = 'unconfirmed'; rule = '15m close below 50.0' }
    funding_rate_pct = @{ value = 0; status = 'observed' }
    open_interest_change_pct = @{ value = $null; status = 'unavailable' }
}

$instruction = @"
Write a concise market brief in the report_language specified in the snapshot.
Use three short paragraphs: market state, evidence, and what to watch.
Aim for 90 to 130 words in English or a similar reading length in another language.
Use only the supplied data. Preserve signs, units, timeframes, and timestamps.
Keep observations, interpretations, and conditional events distinct.
Honor freshness, null values, observed zeros, and confirmation status.
Explain the exact supplied condition to monitor. Mention other levels as reference points. Do not invent a trigger, directional implication, or invalidation rule for them.
Omit trade recommendations. Return only the brief as plain text.
"@

$payload = @{
    model = $model
    messages = @(
        @{ role = 'system'; content = $instruction }
        @{ role = 'user'; content = ($snapshot | ConvertTo-Json -Depth 8 -Compress) }
    )
    temperature = 0
    max_tokens = 4096
    stream = $false
} | ConvertTo-Json -Depth 8 -Compress

$response = Invoke-RestMethod -Method Post -Uri "$gateway/chat/completions" `
    -Headers @{ Authorization = "Bearer $env:CF_LLM_API_KEY" } `
    -ContentType 'application/json' -Body $payload -TimeoutSec 25
$choice = $response.choices[0]
if ($choice.finish_reason -ne 'stop' -or [string]::IsNullOrWhiteSpace($choice.message.content)) {
    throw "Incomplete brief. Finish reason: $($choice.finish_reason)"
}
$choice.message.content
```

The example should describe a bearish 1-hour trend within a 4-hour range. It should say the support break remains unconfirmed and identify a completed 15-minute close below 50.0 as the trigger. The 49.7 quote should be marked stale, the funding rate should remain 0%, and open-interest change should be reported as unavailable.

## Handle failures in the application

- Send the same snapshot and instructions to DeepSeek when Particle-1 returns a transient upstream failure, hits a timeout or rate limit, or returns empty or incomplete text. Set the model ID explicitly so the same route can be tested and diagnosed.
- Check authentication and request configuration when the gateway returns `401` or rejects the request body. Record the error with the requested model ID and HTTP status.
- Before displaying the brief, check that its key values and trigger wording match the snapshot. Review unsupported claims or regenerate the brief when it changes the meaning of a supplied signal.
- Store the snapshot timestamp, requested model ID, returned model ID, and request duration alongside the brief. If both routes fail, show that the brief is unavailable. A previously generated brief can still be shown with its original timestamp and a stale label.
- Keep broker account details, credentials, and unnecessary position data out of the model snapshot. The local gateway forwards inference requests to external providers.
