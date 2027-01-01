# Incident Reports
## INC-4471 Warehouse Collision
On 9 February 2024 an HX-200 struck a racking upright at the Oslo warehouse of Nordlys Logistics. Nobody was hurt. The cause was a stale map: the robot kept an outdated floor plan after the network dropped.
## INC-4502 Fleet Outage
On 17 May 2024 Atlas Fleet Manager was unavailable for 94 minutes. An expired TLS certificate on the message broker blocked every robot from receiving new jobs. Hana Sato ran the review.
## INC-4533 Overheating Pack
On 2 August 2024 a battery in an HX-350 overheated while charging at a paper mill run by Silvapulp. A charger firmware fault ignored the temperature limit. The unit was withdrawn and replaced within three days.
## INC-4560 Miscounted Stock
In October 2024 Pico reported wrong quantities at Brightmart stores because reflective packaging confused the camera. Team Wren retrained the detector with polarised images.
## Follow-up Actions
After the collision, vehicles now stop when their map is older than fifteen minutes. After the outage, certificate renewal was automated and alerts fire thirty days ahead of expiry.
