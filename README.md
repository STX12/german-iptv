# Германия IPTV — автообновляемый плейлист

Плейлист собирается и проверяется автоматически каждые 6 часов через GitHub Actions.
В него попадают только немецкие, австрийские и швейцарские каналы, которые прямо сейчас отдают
рабочий HLS/MPEG-TS поток (проверяются мастер-плейлист/редирект, ключи шифрования и сегменты).

## Ссылка для IPTV-плеера

```
https://stx12.github.io/german-iptv/Deutschland-IPTV.m3u
```

Страница с описанием: https://stx12.github.io/german-iptv/

Запасная raw-ссылка:

```
https://raw.githubusercontent.com/STX12/german-iptv/main/Deutschland-IPTV.m3u
```

## Что внутри

73 канала в группах:

- **DE • Öffentlich-rechtlich** — Das Erste, ZDF, ZDFinfo, ZDFneo, 3sat, ARTE, ARD-alpha, ONE, Phoenix, tagesschau24, KiKA, WDR, NDR, BR, hr, MDR, rbb, SWR, SR, Radio Bremen
- **DE • Privat & Unterhaltung** — RTL, RTL Zwei, VOX, ProSieben, SAT.1, Kabel Eins, sixx, Nitro, SAT.1 Gold, Super RTL, TELE 5, Syfy, AXN Black/White, Comedy Central, Nickelodeon, MTV, HGTV
- **DE • Nachrichten** — n-tv, WELT, N24 Doku, Bild TV, Euronews Deutsch
- **DE • Doku & Wissen** — Autentic History/Travel, Adventure Earth, Terra Mater WILD, Welt der Wunder, Dokusat, RiC
- **DE • Sport** — Sport1, More Than Sports TV, Motorvision+, World of Free Sports, SPORTDIGITAL FREE
- **DE • Musik** — Deluxe Music, Deluxe Dance, Deluxe Rap, Deluxe Lounge, lilo.TV
- **DE • Religion & Lifestyle** — Bibel TV, K-TV
- **AT • Österreich** — ORF 1, ORF 2, ORF III, ORF Sport+, Red Bull TV
- **CH • Schweiz** — SRF info, wetter.tv, Die Neue Zeit TV, TeleTop, TeleBasel, QS24.TV

Платные каналы из исходного списка (Sky, DAZN, Disney, TNT, Sony, National Geographic, History,
Eurosport, DMAX, TLC и др.) в открытом доступе отсутствуют, поэтому в плейлист не включены.

## Как это работает

- `channels.json` — каталог каналов: названия, группы, логотипы, шаблоны совпадений и основные/запасные ссылки.
- `update_playlist.py` — проверяет каждый поток (HLS-плейлист, вариант, ключ шифрования и первый сегмент);
  если основная ссылка отвалилась, пробует запасные и другие публичные источники. Не работающие сейчас каналы
  временно пропускаются и возвращаются, когда появляется рабочий поток.
- `.github/workflows/update.yml` — запуск по расписанию (каждые 6 часов), коммит обновлённого плейлиста
  и публикация на GitHub Pages.

## Локальный запуск

```bash
python3 update_playlist.py
```

Скрипт использует только стандартную библиотеку Python 3 (Python 3.10+).
