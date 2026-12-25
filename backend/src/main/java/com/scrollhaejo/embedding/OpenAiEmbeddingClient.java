package com.scrollhaejo.embedding;

import java.util.Comparator;
import java.util.List;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

/** OpenAI 호환 Embeddings API ({@code POST /embeddings}). OpenRouter 와 OpenAI 모두 같은 형식을 쓴다. */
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
    public List<float[]> embed(List<String> inputs, String apiKey) {
        Response response = restClient.post()
                .uri("/embeddings")
                .header("Authorization", "Bearer " + apiKey)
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
