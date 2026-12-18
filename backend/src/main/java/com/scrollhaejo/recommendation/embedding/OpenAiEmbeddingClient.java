package com.scrollhaejo.recommendation.embedding;

import java.util.Comparator;
import java.util.List;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

/** OpenAI Embeddings API ({@code POST /embeddings}). 입력 여러 개를 한 요청으로 보낸다. */
@Component
public class OpenAiEmbeddingClient {

    private final EmbeddingProperties properties;
    private final RestClient restClient;

    public OpenAiEmbeddingClient(EmbeddingProperties properties) {
        this.properties = properties;
        this.restClient = RestClient.builder().baseUrl(properties.baseUrl()).build();
    }

    record Request(String model, List<String> input) {
    }

    record Response(List<Datum> data) {
    }

    record Datum(int index, float[] embedding) {
    }

    /** inputs 와 같은 순서의 벡터를 돌려준다. */
    public List<float[]> embed(List<String> inputs) {
        Response response = restClient.post()
                .uri("/embeddings")
                .header("Authorization", "Bearer " + properties.apiKey())
                .contentType(MediaType.APPLICATION_JSON)
                .body(new Request(properties.model(), inputs))
                .retrieve()
                .body(Response.class);
        if (response == null || response.data() == null || response.data().size() != inputs.size()) {
            throw new IllegalStateException("embedding response size does not match input size");
        }
        return response.data().stream()
                .sorted(Comparator.comparingInt(Datum::index))
                .map(Datum::embedding)
                .toList();
    }
}
