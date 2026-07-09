FROM continuumio/miniconda3:latest

WORKDIR /app
COPY environment.yml requirements.txt ./
RUN conda env create -f environment.yml && conda clean -afy
COPY . .

ENV PATH=/opt/conda/envs/local-rag-qwen/bin:$PATH
EXPOSE 8000 8501
CMD ["uvicorn", "src.api:app", "--host", "0.0.0.0", "--port", "8000"]
