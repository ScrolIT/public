package com.scrollhaejo.common.web;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.scrollhaejo.common.error.ApiException;
import com.scrollhaejo.common.web.Cursors.ScoreCursor;
import org.junit.jupiter.api.Test;

class CursorsTest {

    @Test
    void scoreCursorRoundTripsExactly() {
        double score = 20752.123456789012;
        ScoreCursor decoded = Cursors.decodeScore(Cursors.encodeScore(score, 42L));

        assertThat(decoded.score()).isEqualTo(score);
        assertThat(decoded.id()).isEqualTo(42L);
    }

    @Test
    void blankCursorMeansFirstPage() {
        assertThat(Cursors.decodeScore(null)).isEqualTo(ScoreCursor.START);
        assertThat(Cursors.decodeId("")).isEqualTo(Long.MAX_VALUE);
    }

    @Test
    void malformedCursorIsRejected() {
        assertThatThrownBy(() -> Cursors.decodeScore("!!!")).isInstanceOf(ApiException.class);
        assertThatThrownBy(() -> Cursors.decodeScore(Cursors.encodeId(1))).isInstanceOf(ApiException.class);
        assertThatThrownBy(() -> Cursors.decodeId(Cursors.encodeScore(1.0, 1))).isInstanceOf(ApiException.class);
    }

    @Test
    void sizeIsClamped() {
        assertThat(Cursors.clampSize(null)).isEqualTo(Cursors.DEFAULT_SIZE);
        assertThat(Cursors.clampSize(0)).isEqualTo(1);
        assertThat(Cursors.clampSize(1000)).isEqualTo(Cursors.MAX_SIZE);
    }
}
