package com.scrollhaejo.auth;

import com.scrollhaejo.auth.dto.LoginRequest;
import com.scrollhaejo.auth.dto.LoginResponse;
import com.scrollhaejo.auth.dto.SignupRequest;
import com.scrollhaejo.auth.dto.SignupResponse;
import com.scrollhaejo.common.error.ApiException;
import com.scrollhaejo.common.error.ErrorCode;
import com.scrollhaejo.user.User;
import com.scrollhaejo.user.UserDomain;
import com.scrollhaejo.user.UserDomainRepository;
import com.scrollhaejo.user.UserRepository;
import java.util.Locale;
import lombok.RequiredArgsConstructor;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 이메일+비밀번호 로컬 로그인만 지원한다 [가정]. 소셜 로그인은 auth_provider 컬럼만 남겨둔 상태. */
@Service
@RequiredArgsConstructor
@Transactional
public class AuthService {

    private final UserRepository userRepository;
    private final UserDomainRepository userDomainRepository;
    private final PasswordEncoder passwordEncoder;
    private final JwtTokenProvider tokenProvider;

    public SignupResponse signup(SignupRequest request) {
        String email = normalize(request.email());
        if (userRepository.existsByEmail(email)) {
            throw new ApiException(ErrorCode.EMAIL_ALREADY_EXISTS);
        }
        UserDomain domain = userDomainRepository.findByCode(request.userDomainCode())
                .orElseThrow(() -> new ApiException(ErrorCode.INVALID_DOMAIN));
        User user = userRepository.save(User.createLocal(
                email, passwordEncoder.encode(request.password()), request.nickname().strip(), domain));
        return new SignupResponse(user.getId(), user.getEmail());
    }

    @Transactional(readOnly = true)
    public LoginResponse login(LoginRequest request) {
        User user = userRepository.findByEmail(normalize(request.email()))
                .filter(u -> u.getPasswordHash() != null)
                .filter(u -> passwordEncoder.matches(request.password(), u.getPasswordHash()))
                .orElseThrow(() -> new ApiException(ErrorCode.INVALID_CREDENTIALS));
        if (!user.isActive()) {
            throw new ApiException(ErrorCode.USER_INACTIVE);
        }
        return new LoginResponse(tokenProvider.issue(user.getId()), tokenProvider.expiresInSeconds());
    }

    private static String normalize(String email) {
        return email.strip().toLowerCase(Locale.ROOT);
    }
}
