---
kind: catalog
id: dagik-earth
description: Dagik Earth (デジタル地球儀) の各コンテンツの元データの一覧。画像そのものは再利用できないので、作り直すための出典の目録として使う。
url: https://www.dagik.org/
access: dagik.net の zip と、国立極地研究所の配信 (ads.nipr.ac.jp/dagik)。出典は dagik.org/DE/Guide/Dagik_Earth_Contents_draft.pdf と配布ページ
license: サイトは All Rights Reserved。画像は公開のリポジトリやデータセットに入れない。作り直すなら元データのライセンスに従う
crs: 2:1 の正距円筒。dagik.net の zip は左端が 180W で 2048 × 1024、極地研は左端が 0 度で 1024 × 512
spatial_coverage: 全球
temporal_coverage: コンテンツごと
as_of:
  checked: 2026-10-29
contents:
- 雲、台風、海面水温、オゾン、塩分、地震、海底の年代、地磁気、森林、地表と夜、オーロラ、電離圏、地殻変動の画像
---

# Dagik Earth の元データ

Dagik Earth の画像は使わず、同じ主題の地図を元データから作り直すための対応表 (2026-10-29 に出典の文書と配布ページで確認)。

| 主題 | 元データ |
|---|---|
| 雲 | NCEP/CPC 4 km Global IR (NASA GES DISC の GPM_MERGIR)。最近の雲と雨は JAXA/EORC GSMaP |
| 台風と海面水温 | IBTrACS と ERSST (NOAA) |
| オゾン、塩分 | NASA TOMS/OMI、ECCO2 |
| 地震 | USGS Centennial Earthquake Catalog |
| 海底の年代 | EarthByte agegrid (Müller 2008) |
| 大陸移動 | Ron Blakey の絵。商用のライセンスで、自由には使えない |
| 地磁気 | IGRF (係数から計算できる) と WDMAM 2007 |
| 森林 | JAXA ALOS/PALSAR (Copyright JAXA/METI) |
| 地表と夜 | NASA Blue Marble NG と city lights |
| オーロラ | IMAGE/FUV (UC Berkeley SSL) |
| 電離圏、地殻変動 | 京都大学の全電子数データベース、GEONET を京都大学が解析したもの |
| 極地研の配信 | AMSR2 (JAXA GCOM-W)、AMSR-E、WindSat、MIROC5 の予測、NCEP 再解析。WRF の BC は極地研自身の計算 |

極地研の配信の例: `/dagik/data/AMSR2/image/dagik_earth/BM.small/AM2SI<YYYYMMDD>D_ITD_EQ.jpg`。
