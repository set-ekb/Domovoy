# YaJarvis

Modules copied from [newfpv/YaJarvis, commit 123a8b42fc7460e5f61aa733278c45139b26af29](https://github.com/newfpv/YaJarvis/tree/123a8b42fc7460e5f61aa733278c45139b26af29/jarvis/core/src) under the MIT license in this directory.

- timers.rs adds only the module declaration for the local [restore adapter](../restore.rs). It lets the adapter use the existing schedule lock and atomic commit.
- stopwatch.rs is unmodified.

The Linux adapter in ../main.rs implements storage, time, notification playback and local IPC. The NUC has no station LED matrix or Bluetooth control plugin. Compatibility functions cover the commands and tests required by these modules only.

[speech_parts.rs](https://github.com/newfpv/YaJarvis/blob/123a8b42fc7460e5f61aa733278c45139b26af29/jarvis/core/src/speech_parts.rs) supplies sentence boundaries, grouping and the three corresponding unit tests. This subset uses the same MIT license. The asynchronous synthesizer and its Tokio tests are omitted. The adapter reads text from stdin and returns JSON, and the local Python audio worker pipelines playback with synthesis.
