import pytest

from app.defaults import DEFAULT_FIELDS
from app.storage import get_storage
from tests.conftest import make_pdf, make_png


async def create(browser, **body):
    return await browser.post("/models", json={"name": "Invoices"} | body)


async def test_model_without_fields_gets_the_eight_defaults(sign_in):
    browser = await sign_in()
    model = (await create(browser)).json()
    assert model["fields"] == DEFAULT_FIELDS == (await browser.get("/default-fields")).json()
    assert len(DEFAULT_FIELDS) == 8


async def test_own_fields_replace_the_defaults_and_keep_their_order(sign_in):
    browser = await sign_in()
    fields = [{"name": "shop", "type": "text"}, {"name": "paid", "type": "boolean"}]
    model = (await create(browser, fields=fields)).json()
    saved = (await browser.get(f"/models/{model['id']}")).json()
    assert [(f["name"], f["type"]) for f in saved["fields"]] == [
        ("shop", "text"),
        ("paid", "boolean"),
    ]


@pytest.mark.parametrize(
    "fields",
    [
        [],
        [{"name": f"f{i}", "type": "text"} for i in range(9)],
        [{"name": "Total", "type": "text"}, {"name": "total ", "type": "number"}],
        [{"name": "  ", "type": "text"}],
        [{"name": "total", "type": "money"}],
    ],
    ids=["none", "nine", "duplicate", "blank", "unknown type"],
)
async def test_invalid_fields_are_refused(sign_in, fields):
    assert (await create(await sign_in(), fields=fields)).status_code == 422


async def test_sample_document(sign_in):
    browser = await sign_in()
    model = (await create(browser)).json()
    assert model["has_sample"] is False
    assert (await browser.get(f"/models/{model['id']}/sample")).status_code == 404
    image = make_png()
    saved = await browser.put(f"/models/{model['id']}/sample", files={"file": ("a.png", image)})
    assert saved.json()["has_sample"] is True
    sample = await browser.get(f"/models/{model['id']}/sample")
    assert (sample.content, sample.headers["content-type"]) == (image, "image/png")


async def test_deleting_a_model_removes_its_jobs_and_files(sign_in):
    browser = await sign_in()
    model = (await create(browser)).json()
    job = (
        await browser.post(
            f"/models/{model['id']}/documents", files={"file": ("a.pdf", make_pdf())}
        )
    ).json()
    key = f"models/{model['id']}/documents/{job['document_id']}.pdf"
    assert await get_storage().get(key)
    assert (await browser.delete(f"/models/{model['id']}")).status_code == 204
    assert (await browser.get(f"/jobs/{job['id']}")).status_code == 404
    with pytest.raises(Exception, match="NoSuchKey"):
        await get_storage().get(key)


async def test_everything_needs_a_login(new_browser):
    browser = new_browser()
    some_id = "00000000-0000-0000-0000-000000000000"
    for method, path in [
        ("GET", "/me"),
        ("GET", "/default-fields"),
        ("GET", "/models"),
        ("POST", "/models"),
        ("GET", f"/models/{some_id}"),
        ("DELETE", f"/models/{some_id}"),
        ("PUT", f"/models/{some_id}/sample"),
        ("GET", f"/models/{some_id}/sample"),
        ("POST", f"/models/{some_id}/documents"),
        ("GET", f"/documents/{some_id}/file"),
        ("GET", "/jobs"),
        ("GET", f"/jobs/{some_id}"),
        ("POST", f"/jobs/{some_id}/retry"),
    ]:
        assert (await browser.request(method, path)).status_code == 401, (method, path)


async def test_users_cannot_reach_each_others_data(sign_in):
    alice, bob = await sign_in("alice"), await sign_in("bob")
    model = (await create(alice)).json()
    files = {"file": ("a.pdf", make_pdf())}
    job = (await alice.post(f"/models/{model['id']}/documents", files=files)).json()
    for method, path, extra in [
        ("GET", f"/models/{model['id']}", {}),
        ("DELETE", f"/models/{model['id']}", {}),
        ("PUT", f"/models/{model['id']}/sample", {"files": files}),
        ("GET", f"/models/{model['id']}/sample", {}),
        ("POST", f"/models/{model['id']}/documents", {"files": files}),
        ("GET", f"/documents/{job['document_id']}/file", {}),
        ("GET", f"/jobs/{job['id']}", {}),
        ("POST", f"/jobs/{job['id']}/retry", {}),
    ]:
        assert (await bob.request(method, path, **extra)).status_code == 404, (method, path)
    assert (await bob.get("/models")).json() == (await bob.get("/jobs")).json() == []
    assert (await alice.get(f"/models/{model['id']}")).status_code == 200
