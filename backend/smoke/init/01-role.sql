-- TEST DOUBLE bootstrap: create the production runtime role only.
-- The test-only role (helix_runtime_test) is deliberately NOT created here.
CREATE ROLE helix_runtime
    LOGIN
    PASSWORD 'rt'
    NOSUPERUSER
    NOBYPASSRLS
    NOREPLICATION;
