import os
import sentry_sdk
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_chroma import Chroma
from ...utils.logger import logging

logger = logging.getLogger("sfa.rag.loader")

def load_vector_db():
    try:
        logger.info("Loading HuggingFace Embeddings (all-MiniLM-L6-v2)...")
        embeddings = HuggingFaceEmbeddings(model_name="all-MiniLM-L6-v2")

        DB_PATH = os.path.join(os.getcwd(), "backend", "core", "RAG", "VectorDB")

        logger.info("Loading ChromaDB from %s", DB_PATH)
        vector_db = Chroma(
            persist_directory=DB_PATH,
            embedding_function=embeddings
        )

        logger.info("Vector DB loaded successfully")
        return vector_db

    except Exception as e:
        logger.error("Error loading Vector DB: %s", e)
        sentry_sdk.capture_exception(e)
        return None
