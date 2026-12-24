"""Generate seed/calendars/holidays-<cc>.json: one public holiday calendar per country.

The countries are the ones with their own name day sets, and Australia. Each spec fills that
country's calendar (titled with the country's name; `ct curate` adds its national days from the
library), every holiday tagged `holiday`. Fixed-date holidays are every-year events (`year` null),
movable ones (Easter and the feasts that hang off it, Midsummer, Mother's Day) get one event
per year asked for. Re-run with a later year and `ct calendar import` the files again to top the
calendars up; events that already exist are reused.

Holidays observed in several countries (Easter, Christmas, May Day...) are one shared event,
so a day page doesn't list twelve copies of Christmas. Where the library already has the
event (New Year's Day, Christmas Day, All Saints' Day...) it is copied from
`seed/events.json` as is, so `ct calendar import` reuses it. National days are per country,
with the name in the country's own language at the start of the description (not where that
is English).

Australia's states set most of their own holidays: the ones kept by a whole state or territory
are listed, each saying where it is a day off. Left out: show days of one city or district, the
Friday before the AFL Grand Final (its date follows the fixture), and the King's Birthday dates
of Queensland and Western Australia (the June one tells about them).

Sources: each country's holiday law (listed in SOURCES), checked against python-holidays.
Days off that only move a holiday off a weekend ("observed" days) are left out.

    python scripts/public_holidays.py 2027 2028
    uvx --with holidays --from python python scripts/public_holidays.py --check 2027 2028
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
LIBRARY = {
    (e["name"], e["month"], e["day"], e["year"]): e
    for e in json.loads((ROOT / "seed" / "events.json").read_text())
}

SOURCES = {
    "LT": "https://lrvalstybe.lt/istatymai/straipsnis/123-straipsnis-svenciu-dienos",
    "LV": "https://likumi.lv/ta/en/en/id/72608-on-holidays-remembrance-days-and-celebration-days",
    "EE": "https://www.riigiteataja.ee/en/eli/ee/527122022003/consolide",
    "PL": "https://api.sejm.gov.pl/eli/acts/DU/2025/296/text.pdf",
    "CZ": "https://ppropo.mpsv.cz/zakon_245_2000",
    "SK": "https://www.nbs.sk/en/about-the-bank/holidays-in-slovakia",
    "HU": "https://njt.jog.gov.hu/jogszabaly/2026-72-00-00.0",
    "HR": "https://narodne-novine.nn.hr/clanci/sluzbeni/2019_11_110_2212.html",
    "BG": "https://gov.bg/en/About-Bulgaria/BULGARIAN-PUBLIC-HOLIDAYS",
    "GR": "https://www.mfa.gr/uk/public-holidays/",
    "SE": "https://data.riksdagen.se/dokument/sfs-1989-253.html",
    "FI": "https://almanakka.helsinki.fi/en/flag-days-and-holidays",
    "AU": "https://www.fairwork.gov.au/employment-conditions/public-holidays",
}

# --------------------------------------------------------------------------- dates


def western_easter(year: int) -> dt.date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return dt.date(year, month, day + 1)


def orthodox_easter(year: int) -> dt.date:
    """Orthodox Easter Sunday: Julian computus, shifted to the Gregorian calendar (1900-2099)."""
    a, b, c = year % 4, year % 7, year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    return dt.date(year, month, day + 1) + dt.timedelta(days=13)


def nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    """The n-th `weekday` (Mon=0) of a month."""
    first = dt.date(year, month, 1)
    return first + dt.timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def weekday_between(year: int, month: int, day: int, weekday: int) -> dt.date:
    """The first `weekday` on or after month/day (e.g. the Saturday from 20 June)."""
    start = dt.date(year, month, day)
    return start + dt.timedelta(days=(weekday - start.weekday()) % 7)


def easter(offset: int):
    return lambda y: western_easter(y) + dt.timedelta(days=offset)


def orthodox(offset: int):
    return lambda y: orthodox_easter(y) + dt.timedelta(days=offset)


MON, TUE, FRI, SAT, SUN = 0, 1, 4, 5, 6

# --------------------------------------------------------------------------- events
# An event is a dict: name, emoji, tags, description, scope, and either `date` (month, day,
# every year) or `rule` (year -> date). "lib" events are copied from the library.


def lib(name: str, month: int, day: int) -> dict:
    row = LIBRARY[(name, month, day, None)]
    return {k: row[k] for k in ("name", "emoji", "scope", "tags", "description")} | {
        "date": (month, day)
    }


def shared(name, emoji, tags, description, *, date=None, rule=None, scope="WW") -> dict:
    return {"name": name, "emoji": emoji, "scope": scope, "tags": tags,
            "description": description, "date": date, "rule": rule}  # fmt: skip


S = {
    # already in the library
    "new_year": lib("New Year's Day", 1, 1),
    "epiphany": lib("Epiphany", 1, 6),
    "all_saints": lib("All Saints' Day", 11, 1),
    "all_souls": lib("All Souls' Day", 11, 2),
    "christmas_eve": lib("Christmas Eve", 12, 24),
    "christmas": lib("Christmas Day", 12, 25),
    "new_years_eve": lib("New Year's Eve", 12, 31),
    "ve_day": lib("V-E Day", 5, 8),
    # new, shared by several countries
    "may_day": shared(
        "May Day", "🌷", "work culture",
        "Labour Day and a welcome to spring, a public holiday across most of Europe: marches "
        "and picnics, and in the Nordics student caps, balloons and sparkling wine.",
        date=(5, 1)),
    "assumption": shared(
        "Assumption Day", "⛪", "faith culture",
        "The Assumption of Mary into heaven, called the Dormition in Orthodox churches, and a "
        "public holiday in much of Catholic and Orthodox Europe.",
        date=(8, 15)),
    "christmas_2": shared(
        "Second Day of Christmas", "🎁", "faith family",
        "The day after Christmas, a public holiday across Central and Northern Europe, often "
        "kept as St Stephen's Day and spent visiting family and friends.",
        date=(12, 26)),
    "cyril_methodius": shared(
        "Saints Cyril and Methodius Day", "📖", "faith history culture",
        "Honours the brothers who brought Christianity and a Slavic alphabet to Great Moravia "
        "in 863. A public holiday in Czechia and Slovakia.",
        date=(7, 5)),
    "czechoslovakia": shared(
        "Czechoslovak Independence Day", "🏛", "history politics",
        "Den vzniku samostatného československého státu in Czech. Czechoslovakia was founded "
        "on 28 October 1918. A day off in Czechia; in Slovakia a state holiday but a working "
        "day.",
        date=(10, 28), scope="CZ"),
    "freedom_democracy": shared(
        "Struggle for Freedom and Democracy Day", "✊", "history rights",
        "Den boja za svobodu a demokracii in Czech. Remembers the student protests of 1939 "
        "and 1989; the second began the Velvet Revolution. A day off in Czechia, a working day "
        "in Slovakia.",
        date=(11, 17), scope="CZ"),
    "good_friday": shared(
        "Good Friday", "✝", "faith",
        "The Friday before Easter, when Christians remember the crucifixion of Jesus. A public "
        "holiday in much of Europe.",
        rule=easter(-2)),
    "easter": shared(
        "Easter", "🐣", "faith family",
        "Christians celebrate the resurrection of Jesus, with church services, painted eggs "
        "and a big family meal.",
        rule=easter(0)),
    "easter_monday": shared(
        "Easter Monday", "🥚", "faith culture",
        "The day after Easter, a public holiday in much of Europe. In Central Europe boys "
        "sprinkle or splash girls with water for luck.",
        rule=easter(1)),
    "ascension": shared(
        "Ascension Day", "☁", "faith",
        "Forty days after Easter, Christians mark Jesus rising to heaven. Always a Thursday, "
        "and a public holiday in Sweden, Finland and much of Western Europe.",
        rule=easter(39)),
    "pentecost": shared(
        "Pentecost Sunday", "🕊", "faith",
        "Fifty days after Easter, Christians remember the Holy Spirit coming down on the "
        "apostles. Also called Whitsun.",
        rule=easter(49)),
    "whit_monday": shared(
        "Whit Monday", "🌳", "faith",
        "The day after Pentecost, a public holiday in Hungary and much of Western Europe.",
        rule=easter(50)),
    "corpus_christi": shared(
        "Corpus Christi", "🌸", "faith culture",
        "The Catholic feast of the Eucharist, 60 days after Easter, with processions through "
        "streets strewn with flowers. A public holiday in Poland and Croatia.",
        rule=easter(60)),
    "orthodox_good_friday": shared(
        "Orthodox Good Friday", "✝", "faith",
        "Orthodox Christians remember the crucifixion; the flower-decked epitaphios is carried "
        "through the streets in the evening.",
        rule=orthodox(-2)),
    "orthodox_holy_saturday": shared(
        "Orthodox Holy Saturday", "🕯", "faith",
        "Orthodox Christians gather at midnight with candles to receive the Holy Light and "
        "greet Easter.",
        rule=orthodox(-1)),
    "orthodox_easter": shared(
        "Orthodox Easter", "🥚", "faith family",
        "Orthodox Christians celebrate the resurrection, cracking red-dyed eggs and greeting "
        "each other with \"Christ is risen!\"",
        rule=orthodox(0)),
    "orthodox_easter_monday": shared(
        "Orthodox Easter Monday", "🐑", "faith family",
        "The day after Orthodox Easter, a public holiday in Greece and Bulgaria, often a "
        "second day of feasting.",
        rule=orthodox(1)),
    "orthodox_pentecost": shared(
        "Orthodox Pentecost", "🕊", "faith",
        "Fifty days after Orthodox Easter, the feast of the Holy Spirit and of the Trinity.",
        rule=orthodox(49)),
    "orthodox_whit_monday": shared(
        "Orthodox Whit Monday", "🌳", "faith",
        "Holy Spirit Monday, the day after Orthodox Pentecost, and a long weekend in Greece.",
        rule=orthodox(50)),
    "midsummer_eve": shared(
        "Midsummer Eve", "🌼", "nature culture",
        "The Friday between 19 and 25 June: maypoles, bonfires, herring and the light night "
        "in Sweden and Finland. A day off for most people, though not an official holiday.",
        rule=lambda y: weekday_between(y, 6, 19, FRI)),
    "midsummer": shared(
        "Midsummer Day", "🌞", "nature culture",
        "The Saturday between 20 and 26 June, an official holiday in Sweden and Finland, where "
        "it is also Finnish Flag Day.",
        rule=lambda y: weekday_between(y, 6, 20, SAT)),
    "nordic_all_saints": shared(
        "All Saints' Day", "🕯", "faith history",
        "Sweden and Finland keep All Saints' Day on the Saturday between 31 October and "
        "6 November, lighting candles on the graves of loved ones.",
        rule=lambda y: weekday_between(y, 10, 31, SAT)),
}  # fmt: skip


def own(cc, lang, native, name, emoji, tags, text, *, date=None, rule=None) -> dict:
    """A holiday of one country, its own-language name (if not English) first in the
    description."""
    text = f"{native} in {lang}. {text}" if native else text
    return {"name": name, "emoji": emoji, "scope": cc, "tags": tags,
            "description": text, "date": date, "rule": rule}  # fmt: skip


COUNTRIES = {
    "LT": ("Lithuania", "Lithuanian", "🌻", "", lambda o: [
        S["new_year"],
        o("Lietuvos valstybės atkūrimo diena", "Lithuanian State Restoration Day", "📜",
          "history politics", "Marks the Act of Independence, signed in Vilnius on "
          "16 February 1918, which brought the Lithuanian state back.", date=(2, 16)),
        o("Lietuvos nepriklausomybės atkūrimo diena", "Lithuanian Independence Restoration Day",
          "🕊", "history politics", "On 11 March 1990 Lithuania became the first Soviet "
          "republic to declare its independence restored.", date=(3, 11)),
        S["easter"], S["easter_monday"], S["may_day"],
        o("Motinos diena", "Mother's Day in Lithuania", "💐", "family love",
          "Lithuania thanks mothers on the first Sunday of May, with flowers and visits home.",
          rule=lambda y: nth_weekday(y, 5, SUN, 1)),
        o("Tėvo diena", "Father's Day in Lithuania", "👨", "family",
          "Lithuania thanks fathers on the first Sunday of June.",
          rule=lambda y: nth_weekday(y, 6, SUN, 1)),
        o("Rasos ir Joninių diena", "Joninės (Midsummer Day)", "🔥", "nature culture",
          "The Day of Dew and St John: the shortest night is spent by bonfires, singing and "
          "looking for the fern flower.", date=(6, 24)),
        o("Valstybės (Lietuvos karaliaus Mindaugo karūnavimo) diena", "Lithuanian Statehood Day",
          "👑", "history culture", "Marks the coronation of Mindaugas, the only king of "
          "Lithuania, in 1253. At 9 pm Lithuanians everywhere sing the national anthem "
          "together.", date=(7, 6)),
        S["assumption"], S["all_saints"], S["all_souls"],
        S["christmas_eve"], S["christmas"], S["christmas_2"],
    ]),
    "LV": ("Latvia", "Latvian", "🌿", "", lambda o: [
        S["new_year"], S["good_friday"], S["easter"], S["easter_monday"], S["may_day"],
        o("Latvijas Republikas Satversmes sapulces sasaukšanas diena",
          "Latvian Constitutional Assembly Day", "🏛", "history politics",
          "The Constitutional Assembly, which wrote Latvia's constitution, first met on "
          "1 May 1920.", date=(5, 1)),
        o("Latvijas Republikas Neatkarības atjaunošanas diena",
          "Latvian Independence Restoration Day", "🕊", "history politics",
          "On 4 May 1990 the Supreme Council voted to restore Latvia's independence. When it "
          "falls on a weekend, the next Monday is a day off.", date=(5, 4)),
        o("Mātes diena", "Mother's Day in Latvia", "💐", "family love",
          "Latvia thanks mothers on the second Sunday of May.",
          rule=lambda y: nth_weekday(y, 5, SUN, 2)),
        S["pentecost"],
        o("Līgo diena", "Līgo Day", "🌿", "nature culture",
          "Midsummer Eve: Latvians wear oak leaf and flower wreaths, sing līgo songs and keep "
          "bonfires burning through the shortest night.", date=(6, 23)),
        o("Jāņu diena", "Jāņi (Midsummer Day)", "🧀", "nature culture",
          "Midsummer Day, after the night of Līgo: caraway cheese, beer and a long rest.",
          date=(6, 24)),
        o("Latvijas Republikas Proklamēšanas diena", "Latvian Proclamation Day", "🎆",
          "history politics", "Latvia's independence day: the republic was proclaimed in "
          "Riga on 18 November 1918. When it falls on a weekend, the next Monday is a day "
          "off.", date=(11, 18)),
        S["christmas_eve"], S["christmas"], S["christmas_2"], S["new_years_eve"],
    ]),
    "EE": ("Estonia", "Estonian", "🌾", "", lambda o: [
        S["new_year"],
        o("iseseisvuspäev", "Estonian Independence Day", "🎆", "history politics",
          "Estonia was declared independent on 24 February 1918. The day starts with the flag "
          "raised at sunrise on Toompea in Tallinn.", date=(2, 24)),
        S["good_friday"], S["easter"], S["may_day"], S["pentecost"],
        o("võidupüha", "Victory Day in Estonia", "🔥", "history",
          "Remembers the 1919 Battle of Võnnu. The President lights a victory fire that is "
          "carried across the country for the Midsummer Eve bonfires.", date=(6, 23)),
        o("jaanipäev", "Jaanipäev (Midsummer Day)", "🌞", "nature culture",
          "Midsummer Day, after a night of bonfires, village swings and singing on St John's "
          "Eve.", date=(6, 24)),
        o("taasiseseisvumispäev", "Estonian Independence Restoration Day", "🕊",
          "history politics", "On 20 August 1991, during the coup attempt in Moscow, the "
          "Supreme Council declared Estonia's independence restored.", date=(8, 20)),
        S["christmas_eve"], S["christmas"], S["christmas_2"],
    ]),
    "PL": ("Poland", "Polish", "🦅", "", lambda o: [
        S["new_year"], S["epiphany"], S["easter"], S["easter_monday"], S["may_day"],
        o("Święto Narodowe Trzeciego Maja", "Polish Constitution Day", "📜", "history politics",
          "Celebrates the Constitution of 3 May 1791, the first modern written constitution "
          "in Europe.", date=(5, 3)),
        S["pentecost"], S["corpus_christi"], S["assumption"], S["all_saints"],
        o("Narodowe Święto Niepodległości", "Polish Independence Day", "🦅", "history politics",
          "Poland regained its independence on 11 November 1918, after 123 years of "
          "partitions.", date=(11, 11)),
        S["christmas_eve"], S["christmas"], S["christmas_2"],
    ]),
    "CZ": ("Czechia", "Czech", "🍺", "", lambda o: [
        S["new_year"],
        o("Den obnovy samostatného českého státu", "Czech Independence Restoration Day", "🤝",
          "history politics", "On 1 January 1993 Czechoslovakia split peacefully and the "
          "independent Czech Republic began.", date=(1, 1)),
        S["good_friday"], S["easter_monday"], S["may_day"], S["ve_day"],
        S["cyril_methodius"],
        o("Den upálení mistra Jana Husa", "Jan Hus Day", "🔥", "history faith",
          "Remembers the church reformer Jan Hus, burned at the stake in Konstanz in 1415.",
          date=(7, 6)),
        o("Den české státnosti", "Czech Statehood Day", "👑", "history faith",
          "St Wenceslas Day, for the Czech patron saint, the \"Good King Wenceslas\" of the "
          "carol, killed in 935.", date=(9, 28)),
        S["czechoslovakia"], S["freedom_democracy"],
        S["christmas_eve"], S["christmas"], S["christmas_2"],
    ]),
    "SK": ("Slovakia", "Slovak", "🏔", " Some state holidays are working days; their "
           "descriptions say so.", lambda o: [
        S["new_year"],
        o("Deň vzniku Slovenskej republiky", "Slovak Republic Day", "🏛", "history politics",
          "The independent Slovak Republic was born on 1 January 1993, when Czechoslovakia "
          "split peacefully.", date=(1, 1)),
        S["epiphany"], S["good_friday"], S["easter_monday"], S["may_day"], S["ve_day"],
        S["cyril_methodius"],
        o("Výročie Slovenského národného povstania", "Slovak National Uprising Day", "⚔",
          "history", "In 1944 Slovaks rose against the Nazi-allied state; the uprising was "
          "crushed after two months.", date=(8, 29)),
        o("Deň Ústavy Slovenskej republiky", "Slovak Constitution Day", "📜",
          "history politics", "Slovakia's constitution was adopted on 1 September 1992. A "
          "state holiday, but a working day since 2025.", date=(9, 1)),
        o("Sedembolestná Panna Mária", "Our Lady of Seven Sorrows", "🙏", "faith",
          "The patron saint of Slovakia. A working day in 2026 and a day off again from 2027.",
          date=(9, 15)),
        S["czechoslovakia"], S["all_saints"], S["freedom_democracy"],
        S["christmas_eve"], S["christmas"], S["christmas_2"],
    ]),
    "HU": ("Hungary", "Hungarian", "🌶", "", lambda o: [
        S["new_year"],
        o("Nemzeti ünnep, március 15.", "Hungarian Revolution Day", "🎗", "history politics",
          "Remembers the 1848 revolution and war of independence against Habsburg rule; people "
          "wear red, white and green cockades.", date=(3, 15)),
        S["good_friday"], S["easter_monday"], S["may_day"], S["whit_monday"],
        o("Az államalapítás ünnepe", "Hungarian State Foundation Day", "👑", "history culture",
          "St Stephen's Day, for the first king and founder of the Hungarian state, ending with "
          "fireworks over the Danube in Budapest.", date=(8, 20)),
        o("Nemzeti ünnep, október 23.", "Hungarian 1956 Revolution Day", "🕯",
          "history politics", "Remembers the 1956 uprising against Soviet rule, and the "
          "Republic of Hungary proclaimed on the same day in 1989.", date=(10, 23)),
        S["all_saints"], S["christmas_eve"], S["christmas"], S["christmas_2"],
    ]),
    "HR": ("Croatia", "Croatian", "⛵", "", lambda o: [
        S["new_year"], S["epiphany"], S["easter"], S["easter_monday"], S["may_day"],
        S["corpus_christi"],
        o("Dan državnosti", "Croatian Statehood Day", "🏛", "history politics",
          "Croatia's first freely elected parliament met on 30 May 1990.", date=(5, 30)),
        o("Dan antifašističke borbe", "Anti-Fascist Struggle Day", "✊", "history",
          "The first Croatian partisan unit was formed near Sisak on 22 June 1941.",
          date=(6, 22)),
        o("Dan pobjede i domovinske zahvalnosti", "Victory and Homeland Thanksgiving Day",
          "🎖", "history", "Marks Operation Storm in 1995 and honours the veterans of the "
          "Croatian War of Independence.", date=(8, 5)),
        S["assumption"], S["all_saints"], lib("Vukovar Massacre Memorial Day", 11, 18),
        S["christmas"], S["christmas_2"],
    ]),
    "BG": ("Bulgaria", "Bulgarian", "🌹", "", lambda o: [
        S["new_year"],
        o("Ден на Освобождението", "Bulgarian Liberation Day", "🦁", "history politics",
          "Bulgaria's national day: the Treaty of San Stefano of 3 March 1878 ended five "
          "centuries of Ottoman rule.", date=(3, 3)),
        S["orthodox_good_friday"], S["orthodox_holy_saturday"], S["orthodox_easter"],
        S["orthodox_easter_monday"], S["may_day"],
        o("Гергьовден", "St George's Day in Bulgaria", "🐉", "faith culture",
          "The Day of Valour and the Bulgarian Army, and a spring feast of roast lamb for "
          "St George.", date=(5, 6)),
        o("Ден на българската азбука, просвета и култура", "Bulgarian Alphabet Day", "🔤",
          "language culture education", "Honours Saints Cyril and Methodius and the Cyrillic "
          "alphabet, with school parades and flowers.", date=(5, 24)),
        o("Ден на Съединението", "Bulgarian Unification Day", "🤝", "history politics",
          "The Principality of Bulgaria and Eastern Rumelia united on 6 September 1885.",
          date=(9, 6)),
        o("Ден на Независимостта", "Bulgarian Independence Day", "🎆", "history politics",
          "Bulgaria declared full independence from the Ottoman Empire on 22 September 1908.",
          date=(9, 22)),
        S["christmas_eve"], S["christmas"], S["christmas_2"],
    ]),
    "GR": ("Greece", "Greek", "🏺", "", lambda o: [
        S["new_year"], S["epiphany"],
        o("Καθαρά Δευτέρα", "Clean Monday", "🪁", "faith culture food",
          "The first day of Orthodox Lent: kites, picnics and flat lagana bread.",
          rule=orthodox(-48)),
        o("Εικοστή Πέμπτη Μαρτίου", "Greek Independence Day", "🎆", "history faith",
          "The start of the 1821 War of Independence, on the feast of the Annunciation, with "
          "school and military parades.", date=(3, 25)),
        S["orthodox_good_friday"], S["orthodox_holy_saturday"], S["orthodox_easter"],
        S["orthodox_easter_monday"], S["may_day"], S["orthodox_pentecost"],
        S["orthodox_whit_monday"], S["assumption"],
        o("Ημέρα του Όχι", "Ohi Day", "✋", "history",
          "Greece said \"No\" to Mussolini's ultimatum on 28 October 1940; parades across the "
          "country.", date=(10, 28)),
        S["christmas"], S["christmas_2"],
    ]),
    "SE": ("Sweden", "Swedish", "🦌", " Midsummer Eve, Christmas Eve and New Year's Eve are "
           "days off for most people, though not official holidays.", lambda o: [
        S["new_year"], S["epiphany"], S["good_friday"], S["easter"], S["easter_monday"],
        S["may_day"], S["ascension"], S["pentecost"],
        o("Sveriges nationaldag", "Swedish National Day", "👑", "history culture",
          "Gustav Vasa was elected king on 6 June 1523, and a new constitution was adopted on "
          "the same date in 1809.", date=(6, 6)),
        S["midsummer_eve"], S["midsummer"], S["nordic_all_saints"],
        S["christmas_eve"], S["christmas"], S["christmas_2"], S["new_years_eve"],
    ]),
    "FI": ("Finland", "Finnish", "🌲", " Midsummer Eve and Christmas Eve are days off for most "
           "people, though not official holidays.", lambda o: [
        S["new_year"], S["epiphany"], S["good_friday"], S["easter"], S["easter_monday"],
        S["may_day"], S["ascension"], S["pentecost"], S["midsummer_eve"], S["midsummer"],
        S["nordic_all_saints"],
        o("Itsenäisyyspäivä", "Finnish Independence Day", "🕯", "history politics",
          "Finland declared independence on 6 December 1917. Two candles burn in many windows, "
          "and the President's ball is on TV.", date=(12, 6)),
        S["christmas_eve"], S["christmas"], S["christmas_2"],
    ]),
    "AU": ("Australia", "", "🦘", " Many holidays belong to one state or territory; each says "
           "where it is a day off.", lambda o: [
        S["new_year"],
        # the same text as in seed/wikidata/observances.json, which has it too
        o("", "Australia Day", "🦘", "history culture community",
          "Australia's national day, marked with citizenship ceremonies, barbecues and awards; "
          "for many Indigenous Australians it is also a day of mourning.", date=(1, 26)),
        o("", "Labour Day in Western Australia", "👷", "work history",
          "Western Australia remembers the campaign for an eight-hour working day on the first "
          "Monday of March.", rule=lambda y: nth_weekday(y, 3, MON, 1)),
        o("", "Labour Day in Victoria", "👷", "work history",
          "Marks the eight-hour working day, won by Melbourne's stonemasons in 1856. Tasmania "
          "has the same day off and calls it Eight Hours Day.",
          rule=lambda y: nth_weekday(y, 3, MON, 2)),
        o("", "Canberra Day", "🎈", "history culture",
          "Australia's capital was named on 12 March 1913. Canberra has the second Monday of "
          "March off, in the season of its hot-air balloon festival.",
          rule=lambda y: nth_weekday(y, 3, MON, 2)),
        o("", "Adelaide Cup Day", "🐎", "fitness culture",
          "South Australia's day off for the Adelaide Cup horse race, in the middle of the "
          "city's festival season.", rule=lambda y: nth_weekday(y, 3, MON, 2)),
        S["good_friday"],
        o("", "Easter Saturday", "🐰", "faith family",
          "The day between Good Friday and Easter, a public holiday in most of Australia and "
          "the heart of a four-day weekend.", rule=easter(-1)),
        S["easter"], S["easter_monday"], lib("Anzac Day", 4, 25),
        o("", "Labour Day in Queensland", "👷", "work history",
          "Queensland keeps Labour Day on the first Monday of May, with union marches. The "
          "Northern Territory has the same day off and calls it May Day.",
          rule=lambda y: nth_weekday(y, 5, MON, 1)),
        o("", "Reconciliation Day", "🤝", "history rights community",
          "A day off in the Australian Capital Territory for respect between Aboriginal and "
          "Torres Strait Islander peoples and other Australians, on or just after the "
          "anniversary of the 1967 referendum.", rule=lambda y: weekday_between(y, 5, 27, MON)),
        o("", "Western Australia Day", "🦢", "history culture community",
          "Celebrates the people and cultures of Western Australia on the first Monday of June. "
          "It was called Foundation Day until 2012, after the colony founded in 1829.",
          rule=lambda y: nth_weekday(y, 6, MON, 1)),
        o("", "King's Birthday", "👑", "history culture",
          "The King's official birthday, a long weekend in most of Australia and the "
          "traditional start of the ski season. Queensland and Western Australia keep it in "
          "spring.", rule=lambda y: nth_weekday(y, 6, MON, 2)),
        o("", "Picnic Day", "🧺", "food nature",
          "The Northern Territory's day off on the first Monday of August, a dry-season long "
          "weekend for picnics and camping.", rule=lambda y: nth_weekday(y, 8, MON, 1)),
        o("", "Labour Day in New South Wales", "👷", "work history",
          "Remembers the campaign for an eight-hour working day on the first Monday of October. "
          "South Australia and the Australian Capital Territory have the same day off.",
          rule=lambda y: nth_weekday(y, 10, MON, 1)),
        o("", "Melbourne Cup Day", "🏇", "fitness culture",
          "\"The race that stops the nation\", on the first Tuesday of November: a day off in "
          "Melbourne and most of Victoria, big hats and office sweepstakes everywhere else.",
          rule=lambda y: nth_weekday(y, 11, TUE, 1)),
        S["christmas"], lib("Boxing Day", 12, 26),
    ]),
}  # fmt: skip


def country_events(cc: str) -> list[dict]:
    _, lang, *_rest, build = COUNTRIES[cc]
    return build(lambda *a, **k: own(cc, lang, *a, **k))


def rows(cc: str, years: list[int]) -> list[dict]:
    out = []
    for ev in country_events(cc):
        dates = [(ev["date"], None)] if ev.get("date") else []
        for y in years if ev.get("rule") else []:
            d = ev["rule"](y)
            dates.append(((d.month, d.day), y))
        for (month, day), year in dates:
            out.append({
                "name": ev["name"], "emoji": ev["emoji"], "month": month, "day": day,
                "year": year, "scope": ev["scope"], "tags": holiday_tags(ev["tags"]),
                "description": ev["description"],
            })  # fmt: skip
    out.sort(key=lambda e: (e["year"] or 0, e["month"], e["day"], e["name"]))
    return out


def dates_in(cc: str, year: int) -> dict[dt.date, list[str]]:
    out: dict[dt.date, list[str]] = {}
    for r in rows(cc, [year]):
        out.setdefault(dt.date(year, r["month"], r["day"]), []).append(r["name"])
    return out


def check(years: list[int]) -> None:
    """Compare with python-holidays (public, plus Slovakia's working-day state holidays and
    Sweden's de facto days off; for Australia, every state's)."""
    import holidays

    extra = {"SE": ("public", "de_facto"), "SK": ("public", "workday")}
    for cc in COUNTRIES:
        for y in years:
            cats = extra.get(cc, ("public",))
            ref: dict[dt.date, str] = {}
            for state in holidays.AU.subdivisions if cc == "AU" else (None,):
                ref |= holidays.country_holidays(
                    cc, subdiv=state, years=y, language="en_US", categories=cats
                )
            ref = {d: n for d, n in ref.items() if "observed" not in n.lower()}
            mine = dates_in(cc, y)
            for d in sorted(ref.keys() - mine.keys()):
                print(f"{cc} {y}: python-holidays has {d} {ref[d]}, we don't")
            for d in sorted(mine.keys() - ref.keys()):
                print(f"{cc} {y}: we have {d} {mine[d]}, python-holidays doesn't")


def holiday_tags(tags: str) -> str:
    """`holiday` first (it marks a day off by law), then the event's own, six at most."""
    return " ".join(list(dict.fromkeys(["holiday", *tags.split()]))[:6])


def main(argv: list[str]) -> None:
    if argv and argv[0] == "--check":
        check([int(a) for a in argv[1:]] or [2027])
        return
    years = [int(a) for a in argv] or [2027]
    span = f"{years[0]}" if len(years) == 1 else f"{years[0]} to {years[-1]}"
    for cc, (country, lang, emoji, note, _build) in COUNTRIES.items():
        events = rows(cc, years)
        names = f", with their {lang} names, and its" if lang else " and"
        spec = {
            "title": country,
            "country": cc,
            "blurb": f"Days marked in {country}: its public holidays{names} national "
            f"days. Holidays that move, like Easter, are listed for {span}."
            f"{note}",
            "emoji": emoji,
            "events": events,
        }
        out = ROOT / "seed" / "calendars" / f"holidays-{cc.lower()}.json"
        out.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n")
        print(f"wrote {len(events)} events to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1:])
