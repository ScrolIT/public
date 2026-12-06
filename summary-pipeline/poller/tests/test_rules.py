import pytest

from poller.rules import ArticleRules


@pytest.mark.parametrize(("source", "point"), [
    ("The award was $21 million.", "2,100만 달러를 지원"),
    ("$27M seed round", "2,700만달러 규모"),
    ("$0.5 billion", "5억 달러"),
    ("$20 million", "2천만 달러"),
    ("₩1 trillion", "1조 원"),
    ("26.3-billion-parameter model", "263억 파라미터"),
    ("over 50 percent off", "50% 할인"),
    ("35 percentage points", "35%포인트 상승"),
    ("a 55-inch screen", "55인치"),
    ("30 minutes", "30분으로"),
    ("limit: 1 MiB", "1MiB로 확대"),
    ("-$2.5 million", "−250만 달러"),
    ("64K tokens", "64,000 토큰"),
    ("OpenAI released eka-1 with NVFP4.", "OpenAI가 Eka-1에서 nvfp4를 지원"),
    ("SK hynix supports C++ and C#.", "SK hynix가 C++과 C#을 지원"),
    ("Update to V1.38 or 1.39.0-rc.1.", "v1.38에서 1.39.0-rc.1로"),
    ("Python 3.10.", "Python 3.10에서"),
])
def test_equivalent_terms(source, point):
    assert ArticleRules("", source).check(point).unseen == []


@pytest.mark.parametrize(("source", "point", "unseen"), [
    ("$21 million", "2,100만 원", ["2,100만 원"]),
    ("$21 million", "2,100억 달러", ["2,100억 달러"]),
    ("50 dollars", "50%", ["50%"]),
    ("35 percent", "35%포인트", ["35%포인트"]),
    ("-$50", "50달러", ["50달러"]),
    ("1 GB and 8 Gb", "1 Gb", ["1 Gb"]),
    ("10 MiB and 1 KiB", "1 MiB", ["1 MiB"]),
    ("Prices fell from $1,399.99 to $699.99.", "50% 할인", ["50%"]),
    ("v1.380, 1.2.30", "v1.38과 1.2.3", ["v1.38", "1.2.3"]),
    ("Python 3.1", "Python 3.10", ["3.10"]),
    ("NVFP40, 4 cores", "NVFP4 사용", ["NVFP4"]),
    ("Uses NVFP4.", "4개", ["4"]),
    ("The OpenAICloud API supports Eka-10.", "OpenAI가 Eka-1을 지원", ["OpenAI", "Eka-1"]),
    ("Pennant Technologies", "Pennant Airlines가 인수", ["Airlines"]),
])
def test_reports_the_whole_missing_expression(source, point, unseen):
    assert ArticleRules("", source).check(point).unseen == unseen


def test_title_and_body_are_both_sources_and_duplicates_keep_first_position():
    rules = ArticleRules("Sale: 50 percent off", "OpenAI released v1.38.")
    assert rules.check("OpenAI가 v1.38을 50% 할인").unseen == []
    assert rules.check("GTC에서 NVFP4와 GTC를 발표").unseen == ["GTC", "NVFP4"]


@pytest.mark.parametrize(("article", "point", "context"), [
    ("The $27M round included $6 million in private funding.", "총투자액 600만 달러", ["600만 달러"]),
    ("The $27M round included $6 million in private funding.", "총투자액 2,700만 달러", ["2,700만 달러"]),
    ("3 participants", "참여자 3명", ["3"]),
    ("Memory limit is 1 MiB.", "MiB 단위", ["MiB"]),
    ("Funding was $6 million.", "달러로 집계", ["달러"]),
    ("50% increase", "% 단위", ["%"]),
    ("다섯 가지 유형, 수천 건의 요청", "다섯가지 유형과 수천 건", ["다섯가지", "수천 건"]),
    ("The value in kg", "kg 단위", ["kg"]),
    ("Python 3.10 and v1.38", "Python 3.10과 v1.38 사용", ["3.10", "v1.38"]),
    ("eka-1 with NVFP4", "Eka-1에서 NVFP4 사용", ["Eka-1", "NVFP4"]),
    ("C++ uses _parse_name and render.", "C++에서 _parse_name과 render() 사용", ["C++", "_parse_name", "render"]),
    ("The function is called render.", "`render` 호출", ["render"]),
    ("The LazyRow class", "LazyRow 사용", ["LazyRow"]),
])
def test_source_presence_does_not_clear_a_context_check(article, point, context):
    check = ArticleRules("", article).check(point)
    assert check.suspect
    assert check.context_terms == context
    assert check.unseen == []


def test_plain_english_words_and_names_only_trigger_when_missing():
    rules = ArticleRules("OpenAI", "training with CUDA")
    assert not rules.check("OpenAI가 CUDA로 training 진행").suspect
    assert not rules.check("원문 배포 시간").suspect
    check = rules.check("OpenAI가 Gemini로 전환")
    assert check.suspect
    assert check.context_terms == []
    assert check.unseen == ["Gemini"]
