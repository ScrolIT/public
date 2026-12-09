package com.scrollhaejo.user;

import com.scrollhaejo.category.Category;
import com.scrollhaejo.category.CategoryRepository;
import com.scrollhaejo.common.error.ApiException;
import com.scrollhaejo.common.error.ErrorCode;
import com.scrollhaejo.user.dto.CategoryPrefDto;
import com.scrollhaejo.user.dto.UpdateUserRequest;
import com.scrollhaejo.user.dto.UserResponse;
import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@RequiredArgsConstructor
@Transactional
public class UserService {

    private final UserRepository userRepository;
    private final UserDomainRepository userDomainRepository;
    private final UserCategoryPrefRepository userCategoryPrefRepository;
    private final CategoryRepository categoryRepository;

    @Transactional(readOnly = true)
    public UserResponse getMe(Long userId) {
        User user = loadUser(userId);
        return UserResponse.of(user, userCategoryPrefRepository.findWithCategoryByUserId(userId));
    }

    /** 온보딩 3스텝과 프로필 화면이 같이 쓴다 (api-spec 2장). */
    public UserResponse updateMe(Long userId, UpdateUserRequest request) {
        User user = loadUser(userId);
        if (request.nickname() != null) {
            user.changeNickname(request.nickname().strip());
        }
        if (request.userDomainCode() != null) {
            user.changeDomain(userDomainRepository.findByCode(request.userDomainCode())
                    .orElseThrow(() -> new ApiException(ErrorCode.INVALID_DOMAIN)));
        }
        if (request.categoryPrefs() != null) {
            replaceCategoryPrefs(user, request.categoryPrefs());
        }
        return UserResponse.of(user, userCategoryPrefRepository.findWithCategoryByUserId(userId));
    }

    /**
     * 전체 교체. 목록에 없는 카테고리는 행을 지워서 기본 가중치 1.0 으로 되돌린다 [가정].
     * 랭킹 쿼리가 "행 없음 = 1.0" 으로 읽으므로 1.0 행을 따로 만들 필요는 없다.
     */
    private void replaceCategoryPrefs(User user, List<CategoryPrefDto> prefs) {
        List<String> codes = prefs.stream().map(CategoryPrefDto::categoryCode).toList();
        if (codes.stream().distinct().count() != codes.size()) {
            throw new ApiException(ErrorCode.DUPLICATE_CATEGORY);
        }
        Map<String, Category> categories = categoryRepository.findByCodeIn(codes).stream()
                .collect(Collectors.toMap(Category::getCode, Function.identity()));
        if (categories.size() != codes.size()) {
            throw new ApiException(ErrorCode.INVALID_CATEGORY);
        }

        userCategoryPrefRepository.deleteAllByUserId(user.getId());
        userCategoryPrefRepository.saveAll(prefs.stream()
                .map(p -> new UserCategoryPref(user, categories.get(p.categoryCode()), p.weight()))
                .toList());
    }

    private User loadUser(Long userId) {
        return userRepository.findWithDomainById(userId)
                .orElseThrow(() -> new ApiException(ErrorCode.USER_NOT_FOUND));
    }
}
