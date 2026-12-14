-- One-time, owner-approved: the standard truck sizes a truck owner picks from when adding a truck.
-- Live had none, so no truck could be added and no bid placed.
-- Each limit is the most a truck of that size may be listed to carry; the owner enters their own
-- payload from the RC, which must not exceed it. Open, closed or container is chosen per truck.
-- Safe to run twice: existing names are left untouched.
BEGIN;
WITH added AS (
INSERT INTO vehicle_categories (id, name, body_type, min_capacity_tonnes, max_capacity_tonnes, description, active, created_at)
VALUES
  (gen_random_uuid(), 'Mini truck, 7–8 ft (Tata Ace class)', 'any', 0.100, 1.000, 'Small city loads such as parcels, furniture and shop goods.', true, now()),
  (gen_random_uuid(), 'Pickup, 8–9 ft (Bolero Pickup class)', 'any', 0.500, 2.000, 'Light loads within a city or to nearby towns.', true, now()),
  (gen_random_uuid(), 'LCV 14 ft', 'any', 1.000, 4.000, 'Light commercial vehicle, 4-wheel.', true, now()),
  (gen_random_uuid(), 'LCV 17 ft', 'any', 2.000, 7.000, 'Light commercial vehicle, 4- or 6-wheel.', true, now()),
  (gen_random_uuid(), 'Truck 19 ft', 'any', 3.000, 9.000, 'Medium truck, 6-wheel.', true, now()),
  (gen_random_uuid(), 'Truck 20–22 ft, 6-wheel', 'any', 5.000, 10.000, 'Medium truck, single rear axle.', true, now()),
  (gen_random_uuid(), 'Truck 24 ft, 10-wheel', 'any', 8.000, 16.000, 'Heavy truck, two rear axles.', true, now()),
  (gen_random_uuid(), 'Container 32 ft, single axle (SXL)', 'any', 4.000, 8.000, 'Long, light loads by volume.', true, now()),
  (gen_random_uuid(), 'Container 32 ft, multi axle (MXL)', 'any', 8.000, 18.000, 'Long loads by volume and weight.', true, now()),
  (gen_random_uuid(), 'Truck 12-wheel', 'any', 12.000, 22.000, 'Heavy truck, multi-axle.', true, now()),
  (gen_random_uuid(), 'Truck 14-wheel', 'any', 15.000, 26.000, 'Heavy truck, multi-axle.', true, now()),
  (gen_random_uuid(), 'Trailer 40 ft', 'any', 15.000, 30.000, 'Flatbed or semi-trailer for heavy or long loads.', true, now())
ON CONFLICT (name) DO NOTHING
RETURNING id)
INSERT INTO audit_logs (id, actor_id, action, entity_type, entity_id, after, created_at)
SELECT gen_random_uuid(), NULL, 'vehicle_categories.seeded', 'vehicle_category', NULL, json_build_object('reason', 'owner-approved standard truck sizes for launch', 'count', count(*)), now()
FROM added HAVING count(*) > 0;
COMMIT;
