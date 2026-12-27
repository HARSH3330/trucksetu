-- One-time, owner-approved (21 Dec 2026): the truck types a truck owner can pick are exactly the nine
-- TransivoX offers, each with its standard inside size so the add-truck form can fill it in.
-- Owners can still correct the size to match their RC. Where the owner's sheet gives a range, the
-- smaller value is used so no truck is listed larger than it is.
-- Tata Ace and Bolero: the sheet gives the whole vehicle's outside size, not the loading space, so these use
-- published loading sizes (27 Dec 2026, owner asked for a web lookup): Ace 7 x 4.8 x 4.8 ft, Bolero 8 x 5 x 4.8 ft,
-- rounded down to the centimetre. The makers' decks are slightly larger (2.20 x 1.49 m and 2.54 x 1.70 m).
-- Every other type is switched off (never deleted): trucks already on one keep their records.
-- Safe to run twice. Run as one transaction, after scripts/add-live-truck-types.sql or on its own.

-- Preview first (read-only): trucks on a type this script switches off.
SELECT vc.name AS type_switched_off, count(cv.id) AS trucks
FROM vehicle_categories vc LEFT JOIN carrier_vehicles cv ON cv.vehicle_category_id = vc.id
WHERE vc.active AND vc.name NOT IN (
  'Mini truck, 7–8 ft (Tata Ace class)', 'Pickup, 8–9 ft (Bolero Pickup class)', 'LCV 14 ft', 'LCV 17 ft',
  'Truck 19 ft', 'Truck 20–22 ft, 6-wheel', 'Truck 22 ft, 6-wheel', 'Truck 24 ft, 10-wheel',
  'Container 32 ft, single axle (SXL)', 'Container 32 ft, multi axle (MXL)')
GROUP BY vc.name ORDER BY vc.name;

BEGIN;
-- The sheet lists this size as 22 ft.
UPDATE vehicle_categories SET name = 'Truck 22 ft, 6-wheel'
WHERE name = 'Truck 20–22 ft, 6-wheel'
  AND NOT EXISTS (SELECT 1 FROM vehicle_categories WHERE name = 'Truck 22 ft, 6-wheel');

WITH wanted (name, min_t, max_t, length_m, width_m, height_m, description) AS (VALUES
  ('Mini truck, 7–8 ft (Tata Ace class)', 0.100, 1.000, 2.130, 1.460, 1.460, 'Small city loads such as parcels, furniture and shop goods.'),
  ('Pickup, 8–9 ft (Bolero Pickup class)', 0.500, 2.000, 2.430, 1.520, 1.460, 'Light loads within a city or to nearby towns.'),
  ('LCV 14 ft', 1.000, 4.000, 4.270, 1.830, 1.830, 'Light commercial vehicle, 4-wheel.'),
  ('LCV 17 ft', 2.000, 7.000, 5.180, 1.830, 2.130, 'Light commercial vehicle, 4- or 6-wheel.'),
  ('Truck 19 ft', 3.000, 9.000, 5.800, 2.100, 2.100, 'Medium truck, 6-wheel.'),
  ('Truck 22 ft, 6-wheel', 5.000, 10.000, 6.700, 2.100, 2.100, 'Medium truck, single rear axle.'),
  ('Truck 24 ft, 10-wheel', 8.000, 16.000, 7.300, 2.300, 2.100, 'Heavy truck, two rear axles.'),
  ('Container 32 ft, single axle (SXL)', 4.000, 8.000, 9.800, 2.400, 2.400, 'Long, light loads by volume.'),
  ('Container 32 ft, multi axle (MXL)', 8.000, 18.000, 9.754, 2.438, 2.438, 'Long loads by volume and weight.')
), upserted AS (
  INSERT INTO vehicle_categories (id, name, body_type, min_capacity_tonnes, max_capacity_tonnes,
                                  internal_length_m, internal_width_m, internal_height_m, description, active, created_at)
  SELECT gen_random_uuid(), name, 'any', min_t, max_t, length_m, width_m, height_m, description, true, now() FROM wanted
  -- Existing types keep their load limits (trucks were checked against them); only the size and switch change.
  ON CONFLICT (name) DO UPDATE SET internal_length_m = EXCLUDED.internal_length_m, internal_width_m = EXCLUDED.internal_width_m,
                                   internal_height_m = EXCLUDED.internal_height_m, active = true
  RETURNING id
), switched_off AS (
  UPDATE vehicle_categories SET active = false
  WHERE active AND name NOT IN (SELECT name FROM wanted)
  RETURNING id
)
INSERT INTO audit_logs (id, actor_id, action, entity_type, entity_id, after, created_at)
SELECT gen_random_uuid(), NULL, 'vehicle_categories.set_offered', 'vehicle_category', NULL,
       json_build_object('reason', 'owner-approved list of nine offered truck types with standard sizes',
                         'offered', (SELECT count(*) FROM upserted), 'switched_off', (SELECT count(*) FROM switched_off)), now();
COMMIT;
