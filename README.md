# Дорожные камеры Lamore

[Актуальная база России](https://mikejxk.github.io/lamore-road-cameras/ru-cameras.gpx.gz) в формате GPX, сжатом gzip. Сборка запускается ежедневно в 06:00 по Новосибирску (23:00 UTC предыдущего дня). Номер репликации Geofabrik, время снимка OSM и число записей указаны в элементе `lamore:snapshot`.

Сборщик включает точки `highway=speed_camera` из выгрузки Geofabrik для России. При первой сборке он читает полный снимок региона. При последующих сборках он применяет изменения по порядку, включая удаление точек и снятие тега. Файл базы служит контрольной точкой для следующей сборки.

Данные © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), выгрузка [Geofabrik](https://download.geofabrik.de/russia/), лицензия [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
