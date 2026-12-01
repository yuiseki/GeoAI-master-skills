---
kind: service
id: realearth
description: SSEC (ウィスコンシン大学) RealEarth の画像 API。衛星の雲画像などを範囲や地図タイルで返す。
url: https://realearth.ssec.wisc.edu/
protocol: http
license: 利用条件と上限の記載は API の文書に無い (2026-11-03 確認)。無料の公開サービスとして、量を増やして迫らない
spatial_coverage: 全球
temporal_coverage: 直近の約 30 日 (720 時刻) だけが残る
as_of:
  measured: 2026-11-03
operations:
- name: image
  method: GET
  path: /api/image
  params:
  - products (例 globalir)、範囲 (bounds) と大きさ、または地図タイルの x、y、z
  returns: 画像。文書は /doc/api.php
gotchas:
- 短い間に量を頼むと、画像に Size limit exceeded の透かしが入る。1 枚の大きさではなく、短い間の量で制限している。
- 制限はしばらく続く。透かしが出たら、時間を置いて (翌日など) やり直す。
---

# RealEarth

2026-11-03 に `globalir` を取って測った。

- 範囲を指定した 1024 × 2048 を 8 枚: 最初の 2〜4 枚はきれいで、以降の 6 枚に「RealEarth by SSEC @ UW-Madison / Size limit exceeded」の帯が 256 行おきに入った。
- ズーム 3 の地図タイル (256 px、64 枚、0.3 秒おき): 27 枚に同じ透かし。
- 全球の 1024 × 512 を 0.5 秒おきに 721 枚 (10/04〜11/03 の全時刻): 透かしは 0 枚。
- 透かしが出た約 7 分後は、15 秒おきにゆっくり頼んでも最初のタイルから透かしが入った。

全球を 1 枚 (1024 × 512、約 0.35 度/画素) で間を空けて取る分にはきれいに取れる。透かしは黒地の帯なので、「値が 8 未満の画素が 3 割を超える行」を数えると検出できる。
