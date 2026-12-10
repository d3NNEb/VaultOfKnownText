"""Tests for grounded answer generation and citation persistence."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.core.database import connect, initialize_database
from backend.answering.qa import ABSTENTION, answer_question
from backend.ingestion.embeddings import embed_document
from backend.ingestion.service import create_library, ingest_document


class AnswerEngine:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.chat_messages = None
        self.chat_calls = []
        self.embed_calls = []

    def embed(self, texts):
        self.embed_calls.append(list(texts))
        return [[1.0, 0.0] for _ in texts]

    def chat(self, messages, *, temperature=0.2, max_tokens=1024):
        self.chat_messages = messages
        self.chat_calls.append(messages)
        return self.answer


class GroundedAnswerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.database = self.root / "knowledge.db"
        initialize_database(self.database)
        self.library_id = create_library(self.database, "Answer tests")
        self.source_path = self.root / "facts.txt"
        self.source_text = "The project began in 2024 and uses a local SQLite database."
        self.source_path.write_text(self.source_text, encoding="utf-8")
        ingested = ingest_document(
            self.database, self.library_id, self.source_path,
            max_words=100, overlap_words=10,
        )
        self.engine = AnswerEngine("The project began in 2024. [S1]")
        embed_document(self.database, ingested.document_id, self.engine)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_answer_is_generated_with_source_context_and_persisted(self) -> None:
        result = answer_question(
            self.database, self.library_id, "When did it begin?", self.engine
        )
        self.assertIn("2024", result.answer)
        self.assertFalse(result.abstained)
        self.assertEqual(len(result.sources), 1)
        self.assertEqual(result.sources[0].filename, "facts.txt")
        self.assertIn("local SQLite database", self.engine.chat_messages[1]["content"])
        with connect(self.database) as connection:
            messages = connection.execute(
                "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY created_at, rowid",
                (result.conversation_id,),
            ).fetchall()
            citations = connection.execute(
                "SELECT chunk_id FROM message_sources WHERE message_id = ?",
                (result.assistant_message_id,),
            ).fetchall()
        self.assertEqual([row["role"] for row in messages], ["user", "assistant"])
        self.assertEqual(len(citations), 1)

    def test_uncited_answer_is_replaced_with_abstention(self) -> None:
        self.engine.answer = "The project began in 2024."
        result = answer_question(
            self.database, self.library_id, "When did it begin?", self.engine
        )
        self.assertEqual(result.answer, ABSTENTION)
        self.assertTrue(result.abstained)
        self.assertEqual(result.sources, ())

    def test_invalid_source_citation_is_replaced_with_abstention(self) -> None:
        self.engine.answer = "It began in 2024. [S99]"
        result = answer_question(
            self.database, self.library_id, "When did it begin?", self.engine
        )
        self.assertEqual(result.answer, ABSTENTION)
        self.assertTrue(result.abstained)

    def test_abstention_does_not_persist_source_citations(self) -> None:
        self.engine.answer = ABSTENTION
        result = answer_question(
            self.database, self.library_id, "Who funded it?", self.engine
        )
        self.assertTrue(result.abstained)
        self.assertEqual(result.sources, ())
        with connect(self.database) as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM message_sources WHERE message_id = ?",
                (result.assistant_message_id,),
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_mixed_mode_separates_document_and_general_knowledge(self) -> None:
        result = answer_question(
            self.database,
            self.library_id,
            "When did it begin?",
            self.engine,
            knowledge_mode="documents_and_general",
        )
        self.assertEqual(len(self.engine.chat_calls), 2)
        self.assertIn("**From your documents**", result.answer)
        self.assertIn("**General knowledge (AI model)**", result.answer)
        self.assertIn("The project began in 2024. [S1]", result.answer)
        self.assertNotIn("[S1]", result.answer.split(
            "**General knowledge (AI model)**", 1
        )[1])
        general_prompt = self.engine.chat_calls[1][-1]["content"]
        self.assertIn("When did it begin?", general_prompt)
        self.assertNotIn("Document answer", general_prompt)
        self.assertNotIn("The project began in 2024.", general_prompt)
        self.assertEqual(len(result.sources), 1)
        self.assertFalse(result.abstained)

    def test_explore_follow_up_removes_generic_intro_before_validation(self) -> None:
        self.engine.answer = (
            "Based on the retrieved documents, here are additional details on using "
            "paracord for shelter construction:\n\n"
            "Tie tarp ridgelines between trees to create a covered shelter. [S1]"
        )
        result = answer_question(
            self.database,
            self.library_id,
            "Explore using paracord for shelter",
            self.engine,
            explore_follow_up=True,
        )
        self.assertTrue(result.answer.startswith("Tie tarp ridgelines"))
        self.assertNotIn("Based on the retrieved documents", result.answer)
        self.assertIn("[S1]", result.answer)

    def test_explore_follow_up_guidance_stays_in_system_prompt(self) -> None:
        answer_question(
            self.database, self.library_id, "Explore using paracord for shelter",
            self.engine, explore_follow_up=True,
        )
        self.assertIn("This is an Explore follow-up.", self.engine.chat_messages[0]["content"])
        self.assertIn("Start immediately with the first new, substantive fact", self.engine.chat_messages[0]["content"])
        self.assertIn("Do not add an introductory sentence or preamble", self.engine.chat_messages[0]["content"])
        self.assertIn("Include safety cautions only when the supplied passages", self.engine.chat_messages[0]["content"])
        self.assertIn("Explore using paracord for shelter", self.engine.chat_messages[-1]["content"])

    def test_explore_follow_up_uses_separate_retrieval_and_display_context(self) -> None:
        result = answer_question(
            self.database,
            self.library_id,
            "Expand on the selected shelter topic. Original question: What can I use paracord for?",
            self.engine,
            explore_follow_up=True,
            retrieval_query="paracord shelter tarp tie frame members",
            display_question="Explore using paracord for shelter",
        )
        self.assertIn("paracord shelter tarp", " ".join(self.engine.embed_calls[-1]))
        self.assertIn("Original question: What can I use paracord for?", self.engine.chat_messages[-1]["content"])
        with connect(self.database) as connection:
            row = connection.execute(
                "SELECT content FROM messages WHERE id = ?", (result.user_message_id,)
            ).fetchone()
        self.assertEqual(row["content"], "Explore using paracord for shelter")

    def test_explore_follow_up_does_not_replay_large_conversation_history(self) -> None:
        first = answer_question(
            self.database, self.library_id, "When did it begin?", self.engine
        )
        result = answer_question(
            self.database,
            self.library_id,
            "Explore the selected topic. Original question: When did it begin?",
            self.engine,
            conversation_id=first.conversation_id,
            explore_follow_up=True,
            retrieval_query="project began 2024",
            display_question="Explore the project date",
        )
        self.assertEqual(len(self.engine.chat_messages), 2)
        prompt_text = "\n".join(item["content"] for item in self.engine.chat_messages)
        self.assertNotIn("The project began in 2024. [S1]", prompt_text)
        self.assertIn("Original question: When did it begin?", prompt_text)
        self.assertFalse(result.abstained)

    def test_explore_follow_up_limits_retrieved_context(self) -> None:
        large_path = self.root / "many_chunks.txt"
        large_path.write_text(
            "Paracord can support a shelter ridgeline and tarp. " * 500,
            encoding="utf-8",
        )
        ingested = ingest_document(
            self.database, self.library_id, large_path,
            max_words=20, overlap_words=0,
        )
        embed_document(self.database, ingested.document_id, self.engine)
        self.engine.answer = "Use paracord to support a shelter ridgeline. [S1]"
        result = answer_question(
            self.database,
            self.library_id,
            "Explore using paracord for shelter",
            self.engine,
            explore_follow_up=True,
            limit=6,
        )
        self.assertLessEqual(len(result.sources), 4)
        self.assertTrue(all(len(source.excerpt) <= 1600 for source in result.sources))

    def test_general_knowledge_explore_follow_up_includes_documents_and_general_knowledge(self) -> None:
        self.engine.answer = "A ridgeline can support a tarp between two trees."
        result = answer_question(
            self.database,
            self.library_id,
            (
                "Explore this general-knowledge topic in greater depth. "
                "Original question: What can I use paracord for? "
                "Selected topic: Shelter. "
                "Previously provided general-knowledge explanation: Use paracord "
                "to secure a tarp ridgeline."
            ),
            self.engine,
            knowledge_mode="documents_and_general",
            explore_follow_up=True,
            display_question="Explore using paracord for shelter",
            general_knowledge_follow_up=True,
        )
        self.assertEqual(len(self.engine.chat_calls), 2)
        self.assertEqual(len(self.engine.embed_calls), 2)
        self.assertIn("**From your documents**", result.answer)
        self.assertIn("**General knowledge (AI model)**", result.answer)
        self.assertIn("No relevant information was found in the indexed documents.", result.answer)
        self.assertIn("ridgeline", result.answer)
        self.assertEqual(result.sources, ())
        self.assertFalse(result.abstained)
        document_prompt = self.engine.chat_messages[0][-1]["content"]
        general_prompt = self.engine.chat_messages[1][-1]["content"]
        self.assertIn("Retrieved source passages for this turn", document_prompt)
        self.assertIn("Original question: What can I use paracord for?", general_prompt)
        self.assertIn("Selected topic: Shelter", general_prompt)
        self.assertIn("Previously provided general-knowledge explanation", general_prompt)
        with connect(self.database) as connection:
            saved_user = connection.execute(
                "SELECT content FROM messages WHERE id = ?", (result.user_message_id,)
            ).fetchone()
            source_count = connection.execute(
                "SELECT COUNT(*) FROM message_sources WHERE message_id = ?",
                (result.assistant_message_id,),
            ).fetchone()[0]
        self.assertEqual(saved_user["content"], "Explore using paracord for shelter")
        self.assertEqual(source_count, 0)

    def test_general_knowledge_prompt_requests_separate_topics_when_appropriate(self) -> None:
        answer_question(
            self.database,
            self.library_id,
            "What are several uses for paracord?",
            self.engine,
            knowledge_mode="documents_and_general",
        )
        system_prompt = self.engine.chat_calls[1][0]["content"]
        self.assertIn("separate concise numbered items", system_prompt)
        self.assertIn("bold topic headings", system_prompt)

    def test_documents_only_does_not_request_general_knowledge(self) -> None:
        answer_question(
            self.database, self.library_id, "When did it begin?", self.engine,
            knowledge_mode="documents_only",
        )
        self.assertEqual(len(self.engine.chat_calls), 1)

    def test_conversation_id_rejects_surrounding_whitespace(self) -> None:
        with self.assertRaisesRegex(ValueError, "surrounding whitespace"):
            answer_question(
                self.database,
                self.library_id,
                "When did it begin?",
                self.engine,
                conversation_id=" conversation-id ",
            )

    def test_conversation_cannot_be_reused_across_libraries(self) -> None:
        first = answer_question(
            self.database, self.library_id, "When did it begin?", self.engine
        )
        other_library_id = create_library(self.database, "Another library")
        with self.assertRaisesRegex(ValueError, "different library"):
            answer_question(
                self.database,
                other_library_id,
                "What database does it use?",
                self.engine,
                conversation_id=first.conversation_id,
            )

    def test_existing_conversation_is_reused(self) -> None:
        first = answer_question(
            self.database, self.library_id, "When did it begin?", self.engine
        )
        second = answer_question(
            self.database, self.library_id, "What database does it use?", self.engine,
            conversation_id=first.conversation_id,
        )
        self.assertEqual(second.conversation_id, first.conversation_id)
        self.assertTrue(any(
            item["role"] == "user" and "When did it begin?" in item["content"]
            for item in self.engine.chat_messages
        ))
        self.assertTrue(any(
            item["role"] == "assistant" and "The project began in 2024." in item["content"]
            for item in self.engine.chat_messages
        ))
        with connect(self.database) as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM messages WHERE conversation_id = ?",
                (first.conversation_id,),
            ).fetchone()[0]
        self.assertEqual(count, 4)


if __name__ == "__main__":
    unittest.main()
