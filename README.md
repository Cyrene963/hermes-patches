# Frozen experiment · Do not install

This branch records an unsuccessful candidate for reproducibility. It is separate from [the regular plugin](https://github.com/Cyrene963/hermes-patches/tree/refactor/native-memory-v2). Use isolated synthetic notebooks only. The production plugin does not expose this experimental mode.

In the held-out subset of [LongMemEval S](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/tree/98d7416c24c778c2fee6e6f3006e7a073259d48f) we wanted to recover reports of past events with a wider byte budget and a conservative local fallback. This altered retrieval task only ingests the user's side of the conversation. Of 223 held-out histories, 208 have marked evidence and 15 have no full answer. In the first group the number of questions with at least one marked turn represented in the delivered context increased from 97 to 112. Coverage of all marked turns rose from 34 to 42.

**This proposal failed its acceptance test.** The count of questions that received at least one unmarked passage rose from 23 to 29. The paired check allowed five questions with new unmarked evidence, and six gained some. An unmarked passage may still be useful, but the extra exposure exceeds the limit set before the comparison. The full aggregate, including a second check after removing marked sources, is in [the experiment record](experiment.json). No real account sessions or generated answers were used.

The archived code uses the same model snapshots and run instructions as the [validation report](https://github.com/Cyrene963/hermes-patches/blob/refactor/native-memory-v2/REPORT.md). To reproduce it, point `runtime` to the multilingual encoder and `LONG_S` to `longmemeval_s_cleaned.json` at the revision linked above. Run the following in an isolated checkout. The two commands rebuild fresh temporary databases for each question. The last command uses only the synthetic fixtures in the repository.

```bash
python3.11 -m regression.probe_longmemeval "$LONG_S" --encoder "$runtime" --withdraw --split test
python3.11 -m regression.probe_longmemeval "$LONG_S" --encoder "$runtime" --withdraw --split test --timeline
python3.11 -m regression.probe_timeline --encoder "$runtime"
```

These probes use local retrieval only. Avoid running them in a personal profile. They measure source exposure. They cannot establish that the chosen passage actually answers the question, that a record is still true, or that the model used it correctly.

## 实验归档，请勿安装

本分支只为复现实验保留。回顾模式提高了检索覆盖率，也在六道题里增加了未标注的材料，超过事前设定的五道上限，因此没有合入日常版。全部使用虚构资料和公开评测数据。执行以上命令即可在独立环境复测。正式试用请使用 [3.1 分支](https://github.com/Cyrene963/hermes-patches/tree/refactor/native-memory-v2)。
