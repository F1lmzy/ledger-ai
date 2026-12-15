-- Local Compose only; never run on a deployed database.
INSERT INTO organizations(org) VALUES ('Alder'), ('Birch') ON CONFLICT DO NOTHING;
INSERT INTO principals(issuer,subject,display_name)
SELECT 'local',s,initcap(s) FROM unnest(ARRAY['partner','counsel','viewer','birch','joint','admin']) s
ON CONFLICT DO NOTHING;
INSERT INTO memberships(org,principal,administrator)
SELECT org,principal,subject IN ('partner','birch','admin') FROM principals CROSS JOIN organizations
WHERE issuer='local' AND ((org='Alder' AND subject IN ('partner','counsel','joint','viewer','admin'))
OR (org='Birch' AND subject IN ('birch','joint')))
ON CONFLICT DO NOTHING;
