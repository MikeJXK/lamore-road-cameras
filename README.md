# Дорожные камеры Lamore

[Базы стран](https://mikejxk.github.io/lamore-road-cameras/) для некоммерческого использования в Lamore. Данные — [SpeedCamOnline.ru](https://speedcamonline.ru/) и [Speedcam.online](https://speedcam.online/). Границы — [Natural Earth 1:10m](https://www.naturalearthdata.com/downloads/10m-cultural-vectors/10m-admin-0-countries/). База может быть неполной.

GitHub Actions ставит ежедневную сборку в очередь в 06:17 по Новосибирску (23:17 UTC). Вручную — Actions → Publish Lamore cameras → Run workflow. При сбое отдельной страны остаётся её последняя полная версия. Дата меняется при изменении данных. После обновления файлов site в main Pages публикует их без повторного сбора.

Сборка локально с Python 3.13 и Shapely 2.1.2 — `python Build-RoadCameras.py RU`. Без параметров собираются все страны. Скрипт запрашивает точки и геометрию контроля, проверяет контуры стран, отбрасывает снятые и непроверенные точки, объединяет повторы идентификаторов. В каталоге borders лежат заранее рассчитанные контуры.

Файл RU.json содержит SHA-256 архива RU.lcm.gz, размер, число точек, время сборки и контрольные счётчики участков. Все страны используют один формат. После распаковки идут LCM4, два ASCII-символа страны, время Unix int64, количество int32, записи по 19 байт и CRC32 предшествующих байтов. Порядок big-endian. Запись содержит идентификатор int64, широту и долготу int32 в десятимиллионных долях градуса, скорость uint8 и курс движения int16. Нулевой лимит означает отсутствие данных, курс −1 обозначает круговой контроль, 360…719 — двусторонний.

Архив ru-cameras.gpx.gz оставлен для совместимости со старыми версиями. © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) · [Geofabrik](https://download.geofabrik.de/russia/) · [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
