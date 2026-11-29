from fastapi.testclient import TestClient

from transitclaim.api import app
from transitclaim.settings import case_records

client=TestClient(app)


def test_openapi_document_exposes_business_domains():
    routes=client.get('/openapi.json').json()['paths']
    assert {'/api/v1/claim_intake', '/api/v1/found_item_register', '/api/v1/route_proximity', '/api/v1/custody_check', '/api/v1/claim_confidence', '/api/v1/handover_journal'}<=routes.keys()
    assert client.get('/docs').status_code==200


def test_case_and_post_serve_same_receipt():
    sample=client.get('/api/v1/cases/primary/result')
    actual=client.post('/api/v1/search',json=case_records()[0]['request'])
    assert sample.status_code==actual.status_code==200
    assert sample.json()==actual.json()
    assert sample.json()['results']


def test_typed_error_is_http_422():
    payload=case_records()[0]['request'].copy(); payload['criteria']={}
    response=client.post('/api/v1/search',json=payload)
    assert response.status_code==422
    assert response.json()['code']=='REQUEST_INVALID'
    assert set(response.json()['fields'])=={'color', 'kind', 'line', 'lost', 'marks', 'stop'}


def test_unknown_case_returns_404():
    response=client.get('/api/v1/cases/unknown/result')
    assert response.status_code==404


def test_evaluate_keeps_empty_truth_count():
    response=client.get('/api/v1/evaluate?cutoff=2')
    assert response.status_code==200
    assert response.json()['cases']==3
    assert response.json()['empty_truth']==1


def test_pickup_plan_endpoint_serves_batch():
    from transitclaim.settings import read_json
    payload=read_json('sample_data/同批取件登记.json')
    response=client.post('/api/v1/pickup_plan',json=payload)
    assert response.status_code==200
    body=response.json()
    assert body['counts']['forms']==3
    assert {entry['form'] for entry in body['entries']}=={'primary','secondary','exception'}


def test_pickup_plan_rejects_invalid_batch():
    response=client.post('/api/v1/pickup_plan',json={'forms':'not-a-list'})
    assert response.status_code==422
    assert response.json()['code']=='PLAN_INVALID'
