package com.scrollhaejo.recommendation;

import java.util.List;

/** float 벡터 계산과 pgvector 텍스트 형식("[0.1,0.2,...]") 변환. */
public final class Vectors {

    private Vectors() {
    }

    public static float[] parse(String text) {
        String body = text.substring(1, text.length() - 1);
        if (body.isEmpty()) {
            return new float[0];
        }
        String[] parts = body.split(",");
        float[] v = new float[parts.length];
        for (int i = 0; i < parts.length; i++) {
            v[i] = Float.parseFloat(parts[i]);
        }
        return v;
    }

    public static String format(float[] v) {
        StringBuilder sb = new StringBuilder(v.length * 10).append('[');
        for (int i = 0; i < v.length; i++) {
            if (i > 0) {
                sb.append(',');
            }
            sb.append(v[i]);
        }
        return sb.append(']').toString();
    }

    public static double cosine(float[] a, float[] b) {
        double dot = 0;
        double na = 0;
        double nb = 0;
        for (int i = 0; i < a.length; i++) {
            dot += a[i] * b[i];
            na += a[i] * a[i];
            nb += b[i] * b[i];
        }
        return na == 0 || nb == 0 ? 0 : dot / Math.sqrt(na * nb);
    }

    /** 가중 평균. weights 는 vectors 와 같은 순서이고 합이 0보다 커야 한다. */
    public static float[] weightedMean(List<float[]> vectors, List<Double> weights) {
        float[] mean = new float[vectors.get(0).length];
        double total = 0;
        for (int i = 0; i < vectors.size(); i++) {
            double w = weights.get(i);
            float[] v = vectors.get(i);
            for (int d = 0; d < mean.length; d++) {
                mean[d] += (float) (w * v[d]);
            }
            total += w;
        }
        for (int d = 0; d < mean.length; d++) {
            mean[d] /= (float) total;
        }
        return mean;
    }
}
