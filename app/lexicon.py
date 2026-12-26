"""Known skill names and their aliases. A JD skill counts only if it is recognised here
(or listed in the job's Naukri key-skills). Whether the CANDIDATE has it is decided by
profile.json -> verified_skills, never by this file."""
import re

SKILLS = {
    # --- Generative AI / LLM ---
    "Generative AI": ["generative ai", "gen ai", "genai", "gen-ai"],
    "LLM": ["llm", "llms", "large language model", "large language models"],
    "Prompt Engineering": ["prompt engineering", "prompt design", "prompting"],
    "RAG": ["rag", "retrieval augmented generation", "retrieval-augmented generation"],
    "LangChain": ["langchain"],
    "LangGraph": ["langgraph"],
    "AI Agents": ["ai agents", "ai agent", "agentic ai", "agentic", "llm agents", "autonomous agents"],
    "Multi-Agent Systems": ["multi-agent", "multi agent", "multiagent"],
    "LLM Evaluation": ["llm evaluation", "llm evals", "llm eval", "evaluation frameworks"],
    "Structured Outputs": ["structured output", "structured outputs"],
    "Function Calling": ["function calling", "tool calling"],
    "Multimodal LLM": ["multimodal", "multi-modal", "vision language model", "vlm", "vlms"],
    "Embeddings": ["embeddings", "embedding models", "vector embeddings"],
    "Vector Databases": ["vector database", "vector databases", "vector db", "vector dbs",
                         "vector store", "vector stores", "vector search"],
    "ChromaDB": ["chromadb", "chroma db", "chroma"],
    "FAISS": ["faiss"],
    "Pinecone": ["pinecone"],
    "Weaviate": ["weaviate"],
    "Qdrant": ["qdrant"],
    "Milvus": ["milvus"],
    "LlamaIndex": ["llamaindex", "llama index", "llama-index"],
    "CrewAI": ["crewai", "crew ai"],
    "AutoGen": ["autogen"],
    "OpenAI API": ["openai", "gpt-4", "gpt-4o", "chatgpt api"],
    "Claude": ["claude", "anthropic"],
    "Llama": ["llama", "llama 2", "llama 3", "llama2", "llama3"],
    "Hugging Face": ["hugging face", "huggingface"],
    "Transformers": ["transformers", "bert", "transformer models"],
    "Fine-tuning": ["fine-tuning", "fine tuning", "finetuning", "lora", "qlora", "peft"],
    "MCP": ["model context protocol", "mcp"],
    "Guardrails": ["guardrails"],
    "NL-to-SQL": ["nl-to-sql", "nl2sql", "text-to-sql", "text to sql"],
    "Speech-to-Text": ["speech-to-text", "speech to text", "speech recognition", "asr", "whisper"],
    "Text-to-Speech": ["text-to-speech", "text to speech", "tts"],
    # --- ML / DS ---
    "Machine Learning": ["machine learning", "ml"],
    "Deep Learning": ["deep learning", "neural network", "neural networks"],
    "Scikit-learn": ["scikit-learn", "scikit learn", "sklearn"],
    "PyTorch": ["pytorch"],
    "TensorFlow": ["tensorflow"],
    "Keras": ["keras"],
    "NLP": ["nlp", "natural language processing"],
    "Computer Vision": ["computer vision", "image processing"],
    "Object Detection": ["object detection"],
    "YOLO": ["yolo", "yolov5", "yolov8"],
    "OpenCV": ["opencv"],
    "OCR": ["ocr", "optical character recognition"],
    "Pandas": ["pandas"],
    "NumPy": ["numpy"],
    "Statistics": ["statistics", "statistical modeling", "statistical modelling", "hypothesis testing"],
    "Time Series": ["time series", "time-series", "forecasting"],
    "Recommendation Systems": ["recommendation system", "recommendation systems", "recommender"],
    "Reinforcement Learning": ["reinforcement learning"],
    "Data Labeling": ["data labeling", "data labelling", "data annotation"],
    # --- Data ---
    "SQL": ["sql"],
    "PySpark": ["pyspark", "spark", "apache spark"],
    "Databricks": ["databricks"],
    "Snowflake": ["snowflake"],
    "Airflow": ["airflow"],
    "Kafka": ["kafka"],
    "Hadoop": ["hadoop", "hive"],
    "ETL": ["etl", "data pipelines", "data pipeline"],
    "MongoDB": ["mongodb", "mongo db"],
    "PostgreSQL": ["postgresql", "postgres"],
    "MySQL": ["mysql"],
    "Redis": ["redis"],
    "Elasticsearch": ["elasticsearch", "elastic search", "opensearch"],
    "Neo4j": ["neo4j", "knowledge graph", "knowledge graphs"],
    "Power BI": ["power bi", "powerbi"],
    "Tableau": ["tableau"],
    "Excel": ["excel", "ms excel", "advanced excel"],
    "Data Visualization": ["data visualization", "data visualisation", "dashboards", "dashboarding"],
    # --- MLOps / Cloud ---
    "MLflow": ["mlflow"],
    "MLOps": ["mlops", "ml ops", "llmops"],
    "Docker": ["docker", "containerization", "containerisation"],
    "Kubernetes": ["kubernetes", "k8s"],
    "CI/CD": ["ci/cd", "ci cd", "cicd", "continuous integration", "github actions"],
    "AWS Bedrock": ["aws bedrock", "amazon bedrock", "bedrock"],
    "AWS": ["aws", "amazon web services"],
    "SageMaker": ["sagemaker"],
    "Azure": ["azure", "azure openai"],
    "GCP": ["gcp", "google cloud", "vertex ai"],
    "Terraform": ["terraform"],
    "Jenkins": ["jenkins"],
    "Linux": ["linux", "unix"],
    # --- Programming ---
    "Python": ["python"],
    "FastAPI": ["fastapi", "fast api"],
    "Flask": ["flask"],
    "Django": ["django"],
    "Streamlit": ["streamlit"],
    "Pydantic": ["pydantic"],
    "REST APIs": ["rest api", "rest apis", "restful", "api development"],
    "PyTest": ["pytest", "unit testing", "unit tests"],
    "Git": ["git", "github", "gitlab", "bitbucket"],
    "JWT": ["jwt"],
    "Microservices": ["microservices", "micro-services"],
    "Java": ["java"],
    "Spring Boot": ["spring boot", "springboot", "spring"],
    "JavaScript": ["javascript"],
    "TypeScript": ["typescript"],
    "React": ["react", "reactjs", "react.js"],
    "Angular": ["angular"],
    "Node.js": ["node.js", "nodejs", "node js"],
    ".NET": [".net", "dotnet", "asp.net"],
    "C#": ["c#"],
    "C++": ["c++"],
    "Scala": ["scala"],
    "HTML/CSS": ["html", "css"],
    "Selenium": ["selenium"],
    "Android": ["android", "kotlin"],
    "iOS": ["ios", "swift"],
    "Flutter": ["flutter"],
    "SAP": ["sap"],
    "Salesforce": ["salesforce"],
}

_PATTERNS = []
for canon, aliases in SKILLS.items():
    for a in sorted(aliases, key=len, reverse=True):
        _PATTERNS.append((canon, re.compile(r"(?<![A-Za-z0-9+#])" + re.escape(a) + r"(?![A-Za-z0-9+#])", re.I)))


def find_skills(text):
    """Return canonical skill names mentioned in text, in order of first appearance."""
    if not text:
        return []
    hits = {}
    for canon, pat in _PATTERNS:
        m = pat.search(text)
        if m and (canon not in hits or m.start() < hits[canon]):
            hits[canon] = m.start()
    # "Machine Learning" alias "ml" also matches inside "AI/ML" which is fine.
    # Drop generic AWS when only Bedrock was meant ("AWS Bedrock").
    if "AWS" in hits and "AWS Bedrock" in hits:
        generic = re.search(r"(?<![A-Za-z])aws(?!\s*bedrock)(?![A-Za-z])", text, re.I)
        if not generic:
            del hits["AWS"]
    return [k for k, _ in sorted(hits.items(), key=lambda kv: kv[1])]


def canon_of(term):
    """Map one free-text key-skill (e.g. from Naukri's skill chips) to a canonical name, or None."""
    found = find_skills(term)
    return found[0] if found else None
