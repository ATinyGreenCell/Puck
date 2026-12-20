"""Finding a paper and getting it to the user, without touching the network.

What matters here: the right paper comes first, only plain https links are ever followed, nothing
inside the lab's own network is ever fetched, and Puck says what really happened to the PDF.
"""

import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from puck_server import commands, papers


def paper(title, **over):
    fields = dict(title=title, authors=["Jane Doe", "John Roe"], year=2024, journal="Plant Cell",
                  doi="10.1000/x", page_url="https://doi.org/10.1000/x", pdf_url="", open_access=False,
                  source="OpenAlex")
    fields.update(over)
    return papers.Paper(**fields)


class SearchWords(unittest.TestCase):
    def test_a_leading_preposition_is_not_part_of_the_question(self):
        # Puck said "Looking for on ...", the "on" of "the paper on" left in (2026-12-14).
        self.assertEqual(papers.search_words("on flowering time in thale cress"),
                         "flowering time in thale cress Arabidopsis thaliana")
        for lead in ("about ", "regarding ", "for ", "concerning "):
            self.assertFalse(papers.search_words(lead + "agarose gels").startswith(lead.strip()))

    def test_a_common_name_gets_its_scientific_one(self):
        # A common name alone found a paper about something else altogether (2026-12-14).
        self.assertIn("Drosophila", papers.search_words("circadian rhythms in fruit fly"))
        # ...but not twice over when they said both.
        said = papers.search_words("Drosophila fruit fly")
        self.assertEqual(said.lower().count("drosophila"), 1)

    def test_nothing_asked_nothing_searched(self):
        self.assertEqual(papers.search_words("   "), "")


class Ranking(unittest.TestCase):
    def test_the_paper_about_what_was_asked_comes_first(self):
        asked = "tissue culture of Phalaenopsis"
        wrong = paper("Tissue culture of Dendrobium", pdf_url="https://x.test/a.pdf", open_access=True)
        right = paper("Tissue culture of Phalaenopsis hybrids", doi="10.1000/y")
        order = papers.merge([wrong, right], asked)
        self.assertEqual(order[0].title, right.title, "a free copy of the wrong paper is still wrong")

    def test_among_equals_the_free_and_newer_one_wins(self):
        asked = "agarose gels"
        old_free = paper("Agarose gels", year=1990, doi="10.1/a", pdf_url="https://x.test/a.pdf")
        new_paywalled = paper("Agarose gels", year=2024, doi="10.1/b")
        self.assertEqual(papers.merge([new_paywalled, old_free], asked)[0].doi, "10.1/a")

    def test_the_same_paper_from_both_catalogues_appears_once(self):
        a = paper("One paper", doi="10.1/same", source="OpenAlex")
        b = paper("One paper", doi="10.1/SAME", source="Europe PMC", pdf_url="https://x.test/a.pdf")
        merged = papers.merge([a, b], "one paper")
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].pdf_url, "https://x.test/a.pdf", "the copy that knows where the PDF is")

    def test_relevance_is_about_the_words_they_used(self):
        asked = "Agrobacterium transformation of Phalaenopsis"
        self.assertGreater(papers.relevance(paper("Agrobacterium transformation of Phalaenopsis"), asked),
                           papers.relevance(paper("Nitrogen nutrition of impatiens"), asked))


class Links(unittest.TestCase):
    def test_only_plain_https(self):
        for bad in ("javascript:alert(1)", "http://x.test/a.pdf", "file:///etc/passwd", "", None,
                    "https://x.test/a pdf", "ftp://x.test/a.pdf"):
            self.assertEqual(papers._https(bad), "", repr(bad))
        self.assertEqual(papers._https("https://x.test/a.pdf"), "https://x.test/a.pdf")

    def test_never_fetches_from_inside_the_network(self):
        async def check():
            for host in ("localhost", "127.0.0.1", "192.168.1.10", "10.0.0.5", "169.254.169.254",
                         "metadata.google.internal", "no-such-host.invalid"):
                self.assertIsNone(await papers.public_address(host), host)
        asyncio.run(check())

    def test_a_file_name_comes_from_the_paper(self):
        name = papers.slug(paper("Specific synthesis of DNA in vitro via a polymerase-catalyzed chain reaction",
                                 authors=["Kary B. Mullis"], year=1987))
        self.assertTrue(name.startswith("1987-mullis-"), name)
        self.assertNotIn("/", name)
        self.assertLessEqual(len(name), 90)

    def test_a_hostile_title_cannot_escape_the_folder(self):
        name = papers.slug(paper("../../etc/passwd \u0000 <script>", authors=["../.."], year=2024))
        self.assertNotIn("/", name)
        self.assertNotIn("..", name)
        self.assertNotIn("\u0000", name)


class Saying(unittest.TestCase):
    def test_a_fetched_copy(self):
        p = paper("A title", pdf_url="https://x.test/a.pdf", open_access=True)
        p.saved = Path("/tmp/a.pdf")
        said = papers.say_found(p, "it's in your papers folder")
        self.assertIn("There's a free copy", said)
        self.assertIn("papers folder", said)

    def test_a_free_copy_the_publisher_would_not_hand_over(self):
        # MDPI answered 403 to the download: Puck must not claim it has the PDF (2026-12-14).
        p = paper("A title", pdf_url="https://x.test/a.pdf", open_access=True)
        said = papers.say_found(p, "the publisher wouldn't hand the PDF over to me, so here's the link")
        self.assertIn("free copy", said)
        self.assertNotIn("papers folder", said)

    def test_a_paywalled_paper_is_called_paywalled(self):
        said = papers.say_found(paper("A title"), "here's the link")
        self.assertIn("paywalled", said)

    def test_the_others_are_offered(self):
        self.assertIn("4 others", papers.say_found(paper("A title"), "here's the link", more=4))
        self.assertNotIn("other", papers.say_found(paper("A title"), "here's the link", more=0))

    def test_the_citation(self):
        self.assertEqual(paper("x", authors=["Kary B. Mullis"], year=1987).cite(), "Mullis, 1987")
        self.assertEqual(paper("x", authors=["A One", "B Two"], year=2020).cite(), "One et al., 2020")
        self.assertEqual(paper("x", authors=[], year=None).cite(), "Unknown")


class TheReadingList(unittest.TestCase):
    def test_it_writes_what_it_found(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "papers"
            finder = papers.Papers(folder)
            p = paper("A fine paper", open_access=True, pdf_url="https://x.test/a.pdf")
            path = finder.note(p, asked_for="orchid tissue culture")
            text = path.read_text()
            self.assertIn("A fine paper", text)
            self.assertIn("10.1000/x", text)
            self.assertIn("orchid tissue culture", text)
            self.assertIn("Open access", text)
            finder.note(paper("Another one", doi="10.1/b"), asked_for="agarose")
            self.assertIn("Another one", path.read_text(), "the list grows, nothing is lost")


class Asking(unittest.TestCase):
    def test_how_a_paper_is_asked_for(self):
        for text in ("send me the paper on Agrobacterium transformation", "email me that paper",
                     "get me the Mullis 1987 paper", "find me papers about orchid tissue culture",
                     "download the paper about agarose gels", "send me that paper"):
            self.assertEqual((commands.parse(text) or commands.Command("none")).kind, "paper", text)

    def test_that_paper_leaves_the_subject_to_the_conversation(self):
        self.assertEqual(commands.parse("send me that paper").text, "")
        self.assertEqual(commands.parse("email me that article").text, "")

    def test_send_me_that_one_is_too_vague_to_act_on(self):
        # Without a word like "paper" it could be anything on the bench: the model answers.
        self.assertIsNone(commands.parse("email me that one"))
        self.assertIsNone(commands.parse("send that to me"))

    def test_the_bench_is_not_a_paper(self):
        for text in ("send me the salt", "email me the protocol", "get me a pipette",
                     "find the gel box", "note that the paper towels are out"):
            self.assertNotEqual((commands.parse(text) or commands.Command("none")).kind, "paper", text)


if __name__ == "__main__":
    unittest.main()
