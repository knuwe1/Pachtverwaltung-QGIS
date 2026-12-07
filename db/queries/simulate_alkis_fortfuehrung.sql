-- ============================================================================
-- simulate_alkis_fortfuehrung.sql
-- Simuliert eine amtliche Katasterfortführung (Flurstückszerlegung) auf dem
-- ersten aktiven Vollflächen-Flurstück eines laufenden Pachtvertrags
-- (funktioniert sowohl mit dem Musterstadt-Bestand als auch mit jedem
-- importierten Echtbestand!).
-- ============================================================================

DO $$
DECLARE
    v_ref           RECORD;
    v_fs            RECORD;
    v_xmid          DOUBLE PRECISION;
    v_ymin          DOUBLE PRECISION;
    v_ymax          DOUBLE PRECISION;
    v_xmin          DOUBLE PRECISION;
    v_xmax          DOUBLE PRECISION;
    v_geom_west     geometry(MultiPolygon, 25832);
    v_geom_ost      geometry(MultiPolygon, 25832);
    v_today_iso     VARCHAR(20) := TO_CHAR(CURRENT_DATE, 'YYYY-MM-DD') || 'T00:00:00Z';
    v_neu_nenner_1  INTEGER;
    v_neu_nenner_2  INTEGER;
    v_gml_1         CHARACTER(16);
    v_gml_2         CHARACTER(16);
    v_fsk_1         VARCHAR(20);
    v_fsk_2         VARCHAR(20);
BEGIN
    -- Wähle ein aktives Flurstück aus einem laufenden Pachtvertrag, das noch nicht fortgeführt wurde
    SELECT r.*, ax.ogc_fid AS ax_fid
    INTO v_ref
    FROM pacht.pacht_flurstueck_ref r
    JOIN public.ax_flurstueck ax ON ax.gml_id = r.alkis_gml_id AND ax.beginnt = r.alkis_beginnt
    WHERE r.status_zuordnung = 'AKTIV'
      AND ax.endet IS NULL
      AND NOT r.ist_teilflaeche_von_fs
    ORDER BY r.id ASC
    LIMIT 1;

    IF v_ref.id IS NULL THEN
        RAISE NOTICE 'Kein geeignetes aktives Vollflächen-Flurstück für die Fortführungs-Simulation gefunden.';
        RETURN;
    END IF;

    SELECT * INTO v_fs
    FROM public.ax_flurstueck
    WHERE ogc_fid = v_ref.ax_fid;

    v_xmin := ST_XMin(v_fs.wkb_geometry) - 10.0;
    v_xmax := ST_XMax(v_fs.wkb_geometry) + 10.0;
    v_ymin := ST_YMin(v_fs.wkb_geometry) - 10.0;
    v_ymax := ST_YMax(v_fs.wkb_geometry) + 10.0;
    v_xmid := (ST_XMin(v_fs.wkb_geometry) + ST_XMax(v_fs.wkb_geometry)) / 2.0;

    v_geom_west := ST_Multi(ST_CollectionExtract(
        ST_Intersection(
            v_fs.wkb_geometry,
            ST_MakeEnvelope(v_xmin, v_ymin, v_xmid, v_ymax, 25832)
        ), 3
    ));

    v_geom_ost := ST_Multi(ST_CollectionExtract(
        ST_Intersection(
            v_fs.wkb_geometry,
            ST_MakeEnvelope(v_xmid, v_ymin, v_xmax, v_ymax, 25832)
        ), 3
    ));

    v_neu_nenner_1 := COALESCE(v_fs.nenner * 10 + 1, 1);
    v_neu_nenner_2 := COALESCE(v_fs.nenner * 10 + 2, 2);
    v_gml_1 := RPAD('DEALKS' || v_fs.zaehler::text || 'N' || v_neu_nenner_1::text, 16, '0');
    v_gml_2 := RPAD('DEALKS' || v_fs.zaehler::text || 'N' || v_neu_nenner_2::text, 16, '0');
    v_fsk_1 := LEFT(v_fs.flurstueckskennzeichen, 14) || LPAD(v_neu_nenner_1::text, 4, '0') || '__';
    v_fsk_2 := LEFT(v_fs.flurstueckskennzeichen, 14) || LPAD(v_neu_nenner_2::text, 4, '0') || '__';

    -- 1. Altes Flurstück auf historisch setzen (endet IS NOT NULL)
    UPDATE public.ax_flurstueck
    SET endet = v_today_iso
    WHERE ogc_fid = v_fs.ogc_fid;

    -- 2. Zwei neue Nachfolge-Flurstücke in ax_flurstueck eintragen
    INSERT INTO public.ax_flurstueck (
        gml_id, beginnt, endet, land, gemarkungsnummer, flurnummer, zaehler, nenner,
        flurstueckskennzeichen, amtlicheflaeche, zeitpunktderentstehung, istgebucht, wkb_geometry
    ) VALUES
        (
            v_gml_1, v_today_iso, NULL,
            v_fs.land, v_fs.gemarkungsnummer, v_fs.flurnummer, v_fs.zaehler, v_neu_nenner_1,
            v_fsk_1, ROUND(ST_Area(v_geom_west)::numeric, 0), CURRENT_DATE,
            v_fs.istgebucht, v_geom_west
        ),
        (
            v_gml_2, v_today_iso, NULL,
            v_fs.land, v_fs.gemarkungsnummer, v_fs.flurnummer, v_fs.zaehler, v_neu_nenner_2,
            v_fsk_2, ROUND(ST_Area(v_geom_ost)::numeric, 0), CURRENT_DATE,
            v_fs.istgebucht, v_geom_ost
        );

    INSERT INTO public.ax_flurstueck_historie (
        vorgaenger_gml_id, vorgaenger_kennzeichen, nachfolger_gml_id, nachfolger_kennzeichen, fortfuehrungsdatum, anlass
    ) VALUES
        (v_fs.gml_id, v_fs.flurstueckskennzeichen, v_gml_1, v_fsk_1, CURRENT_DATE, 'Flurstückszerlegung'),
        (v_fs.gml_id, v_fs.flurstueckskennzeichen, v_gml_2, v_fsk_2, CURRENT_DATE, 'Flurstückszerlegung');
END;
$$;
