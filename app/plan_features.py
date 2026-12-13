"""What each paid plan includes, in words: shown on /billing and in the terms (/terms).
Bank terms 4.10.3 require a full description of what is sold. Keep in step with the landing page's
plan cards (templates/landing.html) and with what the code actually unlocks."""
from __future__ import annotations

PLAN_INFO: dict[str, dict] = {
    "start": {
        "title": "Սկսնակ",
        "for": "Նոր սկսող բլոգերների համար",
        "features": [
            "1 Instagram հաշիվ",
            "Instagram վիճակագրություն",
            "Մրցակիցների համեմատություն՝ 3 մրցակից",
            "Նամակներ մեկ տեղում",
            "Ֆինանսներ (եկամուտ ու ծախս)",
            "AI օգնական՝ 30 հարց ամսական",
        ],
    },
    "pro": {
        "title": "Պրո",
        "for": "Ակտիվ բլոգերների համար",
        "features": [
            "Ամեն ինչ «Սկսնակ»-ից",
            "Մրցակիցներ՝ մինչև 10 + դեմ առ դեմ",
            "Բոտեր՝ մինչև 10 կանոն",
            "Comment → DM ավտոմատացում",
            "AI օգնական՝ անսահմանափակ",
            "Ամսական PDF հաշվետվություն",
        ],
    },
    "business": {
        "title": "Բիզնես",
        "for": "Թիմերի ու գործակալությունների համար",
        "features": [
            "Ամեն ինչ «Պրո»-ից",
            "Մրցակիցներ՝ մինչև 20",
            "Մինչև 3 Instagram հաշիվ",
            "Անսահմանափակ բոտերի կանոններ",
            "Թիմի անդամ՝ մինչև 2",
            "Առաջնահերթ աջակցություն",
            "Տվյալների արտահանում (CSV)",
        ],
    },
}


def features(code: str) -> list[str]:
    return list(PLAN_INFO.get(code, {}).get("features", []))
