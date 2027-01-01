# Software Architecture
## Messaging
Robots talk to Atlas Fleet Manager over MQTT through a broker cluster hosted in Frankfurt. Messages are encrypted and each robot holds its own client certificate.
## Storage
Job history is stored in PostgreSQL and kept for 18 months. Camera images from Pico go to object storage and are erased after 30 days to respect privacy rules.
## Navigation
The navigation stack is called Waypoint. It fuses lidar, wheel odometry and ceiling markers, and replans a route ten times per second. Waypoint is maintained by Team Falcon.
## Deployment
New versions first reach five percent of sites. If error rates stay flat for 48 hours the rollout continues automatically; otherwise the previous version is restored.
## Integration
Warehouse management systems connect through a REST interface. Webhooks announce finished jobs, and clients are limited to 600 requests per minute.
