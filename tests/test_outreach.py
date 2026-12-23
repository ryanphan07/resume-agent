import pytest

from resume_tools.outreach import company_domain, email_guesses

D = "example.com"


def link(domain):
    return f"Read more at https://{domain}/careers today."


@pytest.mark.parametrize("company, wrong", [
    ("Meta", "metabase.com"), ("Box", "dropbox.com"), ("Block", "blockchain.com"), ("Ramp", "rampart.io"),
    ("Apple", "applebees.com"), ("OpenAI", "open.com"),
])
def test_another_companys_domain_is_a_guess(company, wrong):
    assert company_domain(company, link(wrong), f"https://{wrong}/jobs/1")[1] == "guess"
    assert company_domain(company, f"Write to jobs@{wrong}")[1] == "guess"


@pytest.mark.parametrize("company, host, domain", [
    ("Meta", "meta.com", "meta.com"),
    ("Scale AI", "scale.com", "scale.com"),
    ("The Trade Desk", "thetradedesk.com", "thetradedesk.com"),
    ("Two Sigma", "careers.twosigma.com", "twosigma.com"),
    ("Notion Labs", "notion.so", "notion.so"),
    ("Persona", "withpersona.com", "withpersona.com"),
    ("Acme Systems", "acmesystems.com", "acmesystems.com"),
    ("Acme", "mail.acme.co.uk", "acme.co.uk"),
])
def test_company_domain_is_found(company, host, domain):
    assert company_domain(company, link(host)) == (domain, "posting link")
    assert company_domain(company, f"Write to jobs@{host}") == (domain, "posting email")
    assert company_domain(company, "", f"https://{host}/jobs/1") == (domain, "job link")


def test_wrong_link_first_does_not_hide_the_right_one():
    posting = link("metabase.com") + " " + link("meta.com")
    assert company_domain("Meta", posting) == ("meta.com", "posting link")


def test_job_board_links_are_ignored():
    url = "https://boards.greenhouse.io/acme/jobs/1"
    assert company_domain("Acme", link("jobs.lever.co"), url) == ("acme.com", "guess")


def test_plain_name_formats_and_order():
    assert email_guesses("Ann Lee", D) == [f"{f}@{D}" for f in ("ann.lee", "ann", "alee", "ann_lee", "annlee")]


@pytest.mark.parametrize("name, first_guess", [
    ("José Álvarez", "jose.alvarez"),
    ("Søren Łukasz", "soren.lukasz"),
    ("Dr. Ann Lee", "ann.lee"),
    ("Ann Lee, PhD", "ann.lee"),
    ("Prof Ann Lee (she/her) Jr.", "ann.lee"),
    ("Ann Lee Ph.D. III", "ann.lee"),
    ("Mary Smith-Jones", "mary.smithjones"),
    ("Ludwig van Beethoven", "ludwig.vanbeethoven"),
    ("Van Nguyen", "van.nguyen"),
    ("Pat O'Neil", "pat.oneil"),
])
def test_first_guess(name, first_guess):
    assert email_guesses(name, D)[0] == f"{first_guess}@{D}"


@pytest.mark.parametrize("name, dotted", [
    ("Mary Smith-Jones", ["mary.smithjones", "mary.smith-jones", "mary.jones"]),
    ("Ludwig van Beethoven", ["ludwig.vanbeethoven", "ludwig.beethoven"]),
    ("Maria de la Cruz", ["maria.delacruz", "maria.cruz"]),
])
def test_every_last_name_form_comes_first(name, dotted):
    assert email_guesses(name, D)[:len(dotted)] == [f"{f}@{D}" for f in dotted]


@pytest.mark.parametrize("name, domain", [
    ("王伟", D), ("Ann Иванова", D), ("", D), (None, D), ("Dr.", D), ("Ann Lee", ""),
])
def test_no_guess_rather_than_a_wrong_one(name, domain):
    assert email_guesses(name, domain) == []
