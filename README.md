# SentinelOne Mac benchmark

A macOS workload benchmark for small-file I/O, subprocess startup, and native builds. SentinelOne settings were not changed during the measurements.

![Horizontal bars compare the measured slowdown by workload: warm small-file reads took 10.46× as long, while Git make took 1.20×.](docs/assets/sentinelone-before-after.svg)

## Measurements from one Apple Silicon Mac

On the same Mac, the completed suite took **18m 33s before installation and 28m 16s after** (+52.5%). Each run includes all workload groups; Nix dependency acquisition is excluded. Selected figures below are means of the recorded trials.

| Workload | Before | After |
|---|---:|---:|
| Warm reads of 4,096 distinct 4 KiB files, 18 passes | 0.919 s | 9.608 s |
| 16,000 short-lived processes in series | 26.95 s | 128.19 s |
| Git build, make phase | 12.28 s | 14.69 s |

Raw data: [before installation](results/before-20261211-145442-7Q7Ats/) and [after installation](results/after-20261211-152136-DGHbak/). Each includes every recorded trial, build/test logs, run metadata, and the rendered summary. The OS denied some per-process counters after installation. Host disk transfers are system-wide; missing per-process values are not zero. Configure was not an independent timing interval in this before/after suite.

## Separate experiment: macOS vs. an Ubuntu VZ guest

![Elapsed times for ripgrep and Vim builds on macOS, a VM shared folder, and the VM internal disk.](docs/assets/apple-vz-workloads.svg)

SentinelOne remained running on the host. The guest was Ubuntu 24.04 Minimal (arm64, 4 vCPU, 2 GiB RAM) with Lima's Apple Virtualization.framework backend, without a container runtime. The results compare working environments, not the effect of changing security software. macOS and Linux use different system libraries and compiler versions.

| Workload | macOS native | VM internal disk | VM using a Mac shared folder |
|---|---:|---:|---:|
| 20 ripgrep searches of the same public Git source tree | 10.86 s | 0.213 s | 5.49 s |
| Clean Vim build: configure + make -j4 | 47.66 s | 12.86 s | 16.24 s |

The search figures are medians of six trials per condition; output matched across conditions. Vim figures are medians of three complete builds per condition. [Raw search trials and runner snapshots](results/vz-rg-20261211-194629/) · [Raw build trials and logs](results/vz-vim-20261211-195619-IcPKrL/). Older quick runs, incomplete runs, and local working archives are not included.

The figures can be regenerated from the raw trials with `python3 scripts/render_charts.py`.

## 実行方法

## Vimだけをクリーンビルド

`./bench.sh --vim` はVimだけを新品ソースから3回、`make -j4` でビルドします。各回の `configure` と `make` を独立に計測し、Vimのテストや他の負荷は実行しません。コンパイルのログは実行中にも表示します。結果は `results/vim-before-...` または `results/vim-after-...` の `vim.json`、`vim.logs/`、`summary.txt`、`summary.html` に保存します。ソース取得・展開は計時外です。通常の `./bench.sh` の条件は変わりません。

## 短縮版

`./bench.sh --quick` は同じ負荷を各1回、Vim・Git・CPythonもフルビルドを1回ずつ実行します。結果を `results/quick-before-...` または `results/quick-after-...` に分け、本測定の比較には使いません。

## 本測定

Codexを終了し、Macのターミナルからこのディレクトリで **`./bench.sh`** を実行します。導入前に一度、導入後は初回スキャンが落ち着いてから一度、同じ電源・同じファイルシステム・できるだけ同じ稼働条件で実行します。エージェントを停止したり設定を変えたりしません。

NixのPython、Clang、macOS SDKを使います。**AppleのCommand Line Toolsは使わず、インストールしません。** NixpkgsはこのMacの設定と同じリビジョンを固定しています。Nixの準備時間は測定に含めません。`./bench.sh --check` は、単体テストと各プロジェクトのオブジェクト一つのコンパイルのみで、本測定はしません。

| ケース | 条件 | 反復 |
|---|---|---:|
| small | 4,096 × 4 KiB、書き込み・温キャッシュ読み込み・stat・削除。trueを各2,000回、直列／8並列 | 5 |
| fsync | 1,024 × 4 KiB、各ファイルでfsync、待機10秒。true各900回 | 3 |
| bulk | 16 × 1 MiB、1バッチ16 MiB。true各900回 | 3 |
| long | 16,384 × 32 KiB、各ファイルでfsync、待機30秒。trueを各16,000回、直列／8並列 | 2 |
| python | Nix Python＋json/pathlib import、直列／8並列、各1,200回 | 2 |
| python-io | 子Pythonが32 MiBに触れ、512 KiBをwrite/fsync/read。直列／8並列、各1,200回 | 2 |
| vim | console Vim、クリーンソースから `make -j8`。configureと展開は計時外 | 3 |
| git | Gitコア実行ファイル、クリーンソースから `make -j8 git`。GUI・翻訳・Rust・curlによるHTTP転送等は対象外 | 3 |
| cpython | 固定したCPython上流ソース。クリーンな展開から `make -j8`。configure・展開は計時外。PGO・LTOなし | 3 |

- 端末に9グループの進捗バーと各試行の途中値を表示します。グループ間は3、2、1を1行ずつと待機（計時外）。ビルドログはリアルタイムで表示し、ファイルにも残します。
- Vimビルドの直後に、ファイル書き込み・コピー・改名、シェル・ジョブ・端末のカテゴリを測るため、上流の6ファイル（test_writefile、test_filecopy、test_rename、test_system、test_job_fails、test_terminal2）を選び、関数単位では絞らず別区間で計測します。Vimの上流Makefileに合わせて直列で実行し、テストログを `vim.logs/<試行番号>.test.log` に保存します。GitとCPythonのテストは回しません。
- 結果は `results/before-日付-...` または `results/after-日付-...`。各JSONにUTC・現地時刻と各試行、端末と `summary.txt` に全ケースの共通表を出します。`summary.html` はブラウザで開ける同内容のレポートです。処理中と処理後を分け、導入後は完全な導入前ランがあれば同条件の差を表示します。時刻、CPUとI/Oは反復平均、メモリは全反復のサンプル最大です。
- Mac CPUはXNUの全CPU稼働tick（user/system/nice）から換算したCPU秒で、待機tickは除きます。負荷CPUは合成ケースでは計測Python本体（サンプラーを含む）と終了した子プロセス、コンパイルではmakeと回収済み子孫のCPU秒です。
- 最大メモリは約250 ms間隔のプロセスツリーRSS合計と、sentineldの物理フットプリントを別々に観測します。短いピークは見逃し得て、RSSでは共有ページが二重計上され得ます。処理後はCPUとI/Oのみ追跡します。
- `disk0` のMB・転送回数は端末全体。sentineldの読み書きはOSがそのプロセスに計上した別の計数です。導入前に該当プロセスがなければ「未導入」、導入後の権限不足・再起動等で測れなければ「取得不可」で、0にしません。起動状態による自動ラベルなので、導入済みだが停止している状態では実行しないでください。
- 予備データは `results/pilot/` に保存し、本測定の自動比較から除外します。実装は `src/`。

- 計測自身の負荷を確認できるよう、境界の観測にかかった実時間と、メモリサンプラーのCPU秒を各試行のJSONに保存します。iostatとpsは境界でのみ起動します。

### 短いケースの試行内反復

導入前の予備計測から固定した反復数です。導入後も同一設定を使用し、時間に応じて回数を変えません。書き込みと削除は各バッチで別々の実ファイル、読み込みとstatは最初のバッチを繰り返します。

| 設定 | 書き込み・削除 | 温キャッシュ読み込み | stat |
|---|---:|---:|---:|
| small | 5 | 18 | 130 |
| fsync | 20 | 65 | 500 |
| bulk | 768 | 850 | 40000 |
| long | 1 | 4 | 40 |

bulkは一時実ファイルを最大12 GiB使用します。一時ファイルの空き容量を事前に確認します。0.5秒は目標で、下回った試行もそのまま保存して参考値と明示します。
