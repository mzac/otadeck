FROM python:3.15-slim
RUN pip install --no-cache-dir fastapi==0.166.0 "uvicorn[standard]==0.56.0" pyjwt==2.15.1 cryptography==51.0.1
WORKDIR /app
COPY fake_oidc.py .
ENV FAKE_OIDC_ISSUER=http://127.0.0.1:5601
EXPOSE 5601
CMD ["uvicorn", "fake_oidc:app", "--host", "0.0.0.0", "--port", "5601"]
