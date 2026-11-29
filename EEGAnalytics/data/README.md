# Data

Anonymized EMOTIV EPOC recordings (14 channels, 128 Hz): 27 attention and 27 cognitive-load experiments.

```
participants.csv                 participant, task, experiment_id
pb_attention/        {id}-attention.json   {id}-pb.json
eeg_attention/       {id}-attention-eeg.json
pb_cognitive_load/   {id}-memory.json      {id}-pb.json
eeg_cognitive_load/  {id}-memory-eeg.json
```

| File | Contents |
|---|---|
| `{id}-attention.json`, `{id}-memory.json` | Task event log: `match_times`, `latency_times`, `false_positives`, `detectSuccess` (1 = hit, 0 = miss) |
| `{id}-pb.json` | Vendor power bands, one row per sliding window |
| `{id}-*-eeg.json` | Raw EEG samples, 14 channels interleaved |
| `participants.csv` | Maps each recording to an anonymized `BrainSoft Participant N` label (the grouping key for evaluation) |

The files contain no names. Attention experiment 178 and cognitive-load experiment 181 were left out so both tasks have 27 recordings.
