-- Removes the owner-approved TEST requirements added to live on 2026-11-10.
-- Everything hangs off the TEST customer test-demands@transivox.invalid.
-- Run only on the owner's say-so, as one transaction. Audit rows are kept (append-only).
BEGIN;
-- Bids and anything that hangs off them. The TEST customer cannot sign in, so no
-- selections, bookings or payments can exist for these requirements.
DELETE FROM ai_risk_flags WHERE quote_id IN (SELECT q.id FROM quotes q JOIN transport_requests r ON r.id = q.request_id JOIN users u ON u.id = r.customer_id WHERE u.email = 'test-demands@transivox.invalid');
DELETE FROM negotiations WHERE quote_id IN (SELECT q.id FROM quotes q JOIN transport_requests r ON r.id = q.request_id JOIN users u ON u.id = r.customer_id WHERE u.email = 'test-demands@transivox.invalid');
DELETE FROM trip_price_estimates WHERE request_id IN (SELECT r.id FROM transport_requests r JOIN users u ON u.id = r.customer_id WHERE u.email = 'test-demands@transivox.invalid');
DELETE FROM quote_versions WHERE quote_id IN (SELECT q.id FROM quotes q JOIN transport_requests r ON r.id = q.request_id JOIN users u ON u.id = r.customer_id WHERE u.email = 'test-demands@transivox.invalid');
DELETE FROM quotes WHERE request_id IN (SELECT r.id FROM transport_requests r JOIN users u ON u.id = r.customer_id WHERE u.email = 'test-demands@transivox.invalid');
DELETE FROM request_stops WHERE request_id IN (SELECT r.id FROM transport_requests r JOIN users u ON u.id = r.customer_id WHERE u.email = 'test-demands@transivox.invalid');
DELETE FROM cargo_items WHERE request_id IN (SELECT r.id FROM transport_requests r JOIN users u ON u.id = r.customer_id WHERE u.email = 'test-demands@transivox.invalid');
DELETE FROM transport_requests WHERE customer_id IN (SELECT id FROM users WHERE email = 'test-demands@transivox.invalid');
DELETE FROM user_roles WHERE user_id IN (SELECT id FROM users WHERE email = 'test-demands@transivox.invalid');
DELETE FROM users WHERE email = 'test-demands@transivox.invalid';
INSERT INTO audit_logs (id, actor_id, action, entity_type, entity_id, after, created_at)
VALUES (gen_random_uuid(), NULL, 'test_data.deleted', 'user', 'c928a5fa-ab2f-4555-b49f-f69ca5b9ede0', '{"reason": "owner-approved clean-up of live test requirements"}', now());
COMMIT;
