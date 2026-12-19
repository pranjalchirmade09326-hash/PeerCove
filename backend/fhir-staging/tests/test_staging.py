from app.pipeline import stage_document


def test_stage_document_produces_fhir_bundle():
    bundle = stage_document(
        patient_id="pat-123",
        title="Intake Summary",
        raw_text="Member reports improved sleep.",
    )
    assert bundle["resourceType"] == "Bundle"
    assert bundle["type"] == "transaction"
    doc = bundle["entry"][0]["resource"]
    assert doc["resourceType"] == "DocumentReference"
    assert doc["subject"]["reference"] == "Patient/pat-123"
