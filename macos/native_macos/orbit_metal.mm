#import <AppKit/AppKit.h>
#import <CoreVideo/CoreVideo.h>
#import <Metal/Metal.h>
#import <QuartzCore/QuartzCore.h>
#include <stdint.h>
#include <math.h>
#include <algorithm>

static NSString *const kMetalShaderSource = @R"(
#include <metal_stdlib>
using namespace metal;

struct VertexOut {
    float4 position [[position]];
    float2 uv;
};

struct RenderUniforms {
    float2 scale;
    float3x3 yuvMatrix;
    float3 yuvOffset;
    int colorTrc;      // 16 = PQ (ST.2084), 18 = HLG, 0 = SDR
    int is10Bit;
    float hdrHeadroom; // max EDR headroom (>= 1.0)
};

vertex VertexOut orbit_vertex(uint vid [[vertex_id]],
                              constant RenderUniforms &u [[buffer(0)]]) {
    const float2 pos[4] = {
        float2(-1.0,  1.0),
        float2( 1.0,  1.0),
        float2(-1.0, -1.0),
        float2( 1.0, -1.0)
    };
    const float2 tex[4] = {
        float2(0.0, 0.0),
        float2(1.0, 0.0),
        float2(0.0, 1.0),
        float2(1.0, 1.0)
    };
    VertexOut out;
    out.position = float4(pos[vid] * u.scale, 0.0, 1.0);
    out.uv = tex[vid];
    return out;
}

static inline float3 pq_to_linear(float3 v) {
    const float m1 = 0.1593017578125;
    const float m2 = 78.84375;
    const float c1 = 0.8359375;
    const float c2 = 18.8515625;
    const float c3 = 18.6875;
    float3 vp = pow(clamp(v, 0.0, 1.0), 1.0 / m2);
    float3 num = max(vp - c1, 0.0);
    float3 den = max(c2 - c3 * vp, 1e-6);
    // 10000 nits reference scaled relative to ~100-200 nits SDR white
    return pow(num / den, 1.0 / m1) * 50.0;
}

static inline float3 hlg_to_linear(float3 v) {
    const float a = 0.17883277;
    const float b = 0.28466892;
    const float c = 0.55991073;
    float3 e = clamp(v, 0.0, 1.0);
    float3 low = (e * e) / 3.0;
    float3 high = (exp((e - c) / a) + b) / 12.0;
    float3 linear = mix(low, high, step(0.5, e));
    return linear * 4.0;
}

static inline float3 tonemap_edr(float3 linear2020, float headroom) {
    // Simple BT.2020 -> linear sRGB matrix
    const float3x3 m2020ToSrgb = float3x3(
        float3( 1.6605, -0.1246, -0.0182),
        float3(-0.5876,  1.1329, -0.1006),
        float3(-0.0728, -0.0083,  1.1187)
    );
    float3 rgb = max(m2020ToSrgb * linear2020, 0.0);
    float peak = max(max(rgb.r, rgb.g), max(rgb.b, 1e-5));
    float target = max(headroom, 1.0);
    if (peak > target) {
        // Smooth Reinhard shoulder compression preserving HDR saturation
        float mapped = (peak * (1.0 + peak / (target * target))) / (1.0 + peak);
        rgb *= (mapped / peak);
    }
    return rgb;
}

fragment float4 orbit_fragment(VertexOut in [[stage_in]],
                               texture2d<float> texY [[texture(0)]],
                               texture2d<float> texUV [[texture(1)]],
                               constant RenderUniforms &u [[buffer(0)]]) {
    constexpr sampler s(address::clamp_to_edge, filter::linear);
    float y = texY.sample(s, in.uv).r;
    float2 uv = texUV.sample(s, in.uv).rg;
    float3 yuv = float3(y, uv.x, uv.y) - u.yuvOffset;
    float3 rgb = u.yuvMatrix * yuv;
    if (u.colorTrc == 16) {
        rgb = tonemap_edr(pq_to_linear(rgb), u.hdrHeadroom);
    } else if (u.colorTrc == 18) {
        rgb = tonemap_edr(hlg_to_linear(rgb), u.hdrHeadroom);
    } else {
        rgb = clamp(rgb, 0.0, 1.0);
    }
    return float4(rgb, 1.0);
}
)";

struct RenderUniforms {
    float scale[2];
    float _pad0[2];
    float yuvMatrix[12]; // 3x3 padded as float3x3 (3 columns of 4 floats in Metal!)
    float yuvOffset[4];  // float3 padded to 16 bytes
    int32_t colorTrc;
    int32_t is10Bit;
    float hdrHeadroom;
    float _pad1;
};

struct OrbitMetalContext {
    __weak NSView *hostView = nil;
    CAMetalLayer *layer = nil;
    id<MTLDevice> device = nil;
    id<MTLCommandQueue> queue = nil;
    id<MTLRenderPipelineState> sdrPipeline = nil;
    id<MTLRenderPipelineState> hdrPipeline = nil;
    CVMetalTextureCacheRef texCache = nullptr;
    CGColorSpaceRef sdrColorSpace = nullptr;
    CGColorSpaceRef hdrColorSpace = nullptr;
    int width = 1280;
    int height = 720;
    double scale = 1.0;
    bool currentHdr = false;
    uint32_t frameCounter = 0;
};

static id<MTLRenderPipelineState> buildPipeline(id<MTLDevice> device, id<MTLLibrary> lib, MTLPixelFormat fmt) {
    MTLRenderPipelineDescriptor *desc = [[MTLRenderPipelineDescriptor alloc] init];
    desc.vertexFunction = [lib newFunctionWithName:@"orbit_vertex"];
    desc.fragmentFunction = [lib newFunctionWithName:@"orbit_fragment"];
    desc.colorAttachments[0].pixelFormat = fmt;
    NSError *err = nil;
    id<MTLRenderPipelineState> pso = [device newRenderPipelineStateWithDescriptor:desc error:&err];
    return pso;
}

static void fillYuvMatrix(RenderUniforms &u, int colorspace, int colorRange) {
    bool full = (colorRange == 2); // AVCOL_RANGE_JPEG = 2
    float yScale = full ? 1.0f : (255.0f / 219.0f);
    float uvScale = full ? 1.0f : (255.0f / 224.0f);
    u.yuvOffset[0] = full ? 0.0f : (16.0f / 255.0f);
    u.yuvOffset[1] = 128.0f / 255.0f;
    u.yuvOffset[2] = 128.0f / 255.0f;
    u.yuvOffset[3] = 0.0f;

    float kr = 0.2126f, kb = 0.0722f; // BT.709 default
    if (colorspace == 9 || colorspace == 10) {
        kr = 0.2627f; kb = 0.0593f; // BT.2020
    } else if (colorspace == 5 || colorspace == 6) {
        kr = 0.2990f; kb = 0.1140f; // BT.601
    }
    float kg = 1.0f - kr - kb;
    // Column-major float3x3 in Metal:
    // col 0 (Y multiplier)
    u.yuvMatrix[0] = yScale;
    u.yuvMatrix[1] = yScale;
    u.yuvMatrix[2] = yScale;
    u.yuvMatrix[3] = 0.0f;
    // col 1 (Cb / U multiplier)
    u.yuvMatrix[4] = 0.0f;
    u.yuvMatrix[5] = -uvScale * 2.0f * (1.0f - kb) * (kb / kg);
    u.yuvMatrix[6] = uvScale * 2.0f * (1.0f - kb);
    u.yuvMatrix[7] = 0.0f;
    // col 2 (Cr / V multiplier)
    u.yuvMatrix[8] = uvScale * 2.0f * (1.0f - kr);
    u.yuvMatrix[9] = -uvScale * 2.0f * (1.0f - kr) * (kr / kg);
    u.yuvMatrix[10] = 0.0f;
    u.yuvMatrix[11] = 0.0f;
}

extern "C" {

void *orbit_metal_attach(uintptr_t nsview_ptr) {
    NSView *view = (__bridge NSView *)(void *)nsview_ptr;
    if (!view) return nullptr;
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device) return nullptr;
    NSError *err = nil;
    id<MTLLibrary> lib = [device newLibraryWithSource:kMetalShaderSource options:nil error:&err];
    if (!lib) return nullptr;

    id<MTLRenderPipelineState> sdr = buildPipeline(device, lib, MTLPixelFormatBGRA8Unorm);
    id<MTLRenderPipelineState> hdr = buildPipeline(device, lib, MTLPixelFormatRGBA16Float);
    if (!sdr || !hdr) return nullptr;

    OrbitMetalContext *ctx = new OrbitMetalContext();
    ctx->hostView = view;
    ctx->device = device;
    ctx->queue = [device newCommandQueue];
    ctx->sdrPipeline = sdr;
    ctx->hdrPipeline = hdr;
    ctx->sdrColorSpace = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    ctx->hdrColorSpace = CGColorSpaceCreateWithName(kCGColorSpaceExtendedLinearSRGB);
    CVMetalTextureCacheCreate(kCFAllocatorDefault, nullptr, device, nullptr, &ctx->texCache);

    [view setWantsLayer:YES];
    CAMetalLayer *layer = [CAMetalLayer layer];
    layer.device = device;
    layer.pixelFormat = MTLPixelFormatBGRA8Unorm;
    layer.colorspace = ctx->sdrColorSpace;
    layer.framebufferOnly = YES;
    layer.presentsWithTransaction = NO;
    layer.displaySyncEnabled = YES;
    if (@available(macOS 10.13.2, *)) {
        layer.maximumDrawableCount = 3;
    }
    layer.needsDisplayOnBoundsChange = NO;
    layer.opaque = YES;
    layer.zPosition = -1.0;
    layer.autoresizingMask = kCALayerWidthSizable | kCALayerHeightSizable;
    double backing = view.window ? view.window.backingScaleFactor : 2.0;
    ctx->scale = backing > 0 ? backing : 2.0;
    ctx->width = std::max(1, (int)view.bounds.size.width);
    ctx->height = std::max(1, (int)view.bounds.size.height);
    layer.frame = view.bounds;
    layer.contentsScale = ctx->scale;
    layer.drawableSize = CGSizeMake(ctx->width * ctx->scale, ctx->height * ctx->scale);
    [view.layer insertSublayer:layer atIndex:0];
    ctx->layer = layer;
    return ctx;
}

void orbit_metal_resize(void *raw_ctx, int width, int height, double scale) {
    if (!raw_ctx) return;
    OrbitMetalContext *ctx = static_cast<OrbitMetalContext *>(raw_ctx);
    ctx->width = std::max(1, width);
    ctx->height = std::max(1, height);
    if (scale > 0.0) ctx->scale = scale;
    if (ctx->layer) {
        [CATransaction begin];
        [CATransaction setDisableActions:YES];
        ctx->layer.frame = CGRectMake(0, 0, ctx->width, ctx->height);
        ctx->layer.contentsScale = ctx->scale;
        ctx->layer.drawableSize = CGSizeMake(ctx->width * ctx->scale, ctx->height * ctx->scale);
        [CATransaction commit];
    }
}

int orbit_metal_render(void *raw_ctx, uintptr_t pixel_buf_ptr, int src_w, int src_h,
                       int picture_mode, int colorspace, int color_trc, int color_range) {
    if (!raw_ctx || !pixel_buf_ptr) return -1;
    OrbitMetalContext *ctx = static_cast<OrbitMetalContext *>(raw_ctx);
    if (!ctx->layer || !ctx->texCache) return -1;

    CVPixelBufferRef px = (CVPixelBufferRef)(void *)pixel_buf_ptr;
    OSType pixFmt = CVPixelBufferGetPixelFormatType(px);
    bool is10Bit = (pixFmt == kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange ||
                    pixFmt == kCVPixelFormatType_420YpCbCr10BiPlanarFullRange);
    bool isHdr = (color_trc == 16 || color_trc == 18 || is10Bit);
    if (colorspace == 0 && isHdr) colorspace = 9; // default BT.2020 when HDR metadata absent
    if (color_trc == 0 && is10Bit) color_trc = 16; // default PQ on P010

    if (ctx->currentHdr != isHdr) {
        ctx->currentHdr = isHdr;
        ctx->layer.wantsExtendedDynamicRangeContent = isHdr ? YES : NO;
        ctx->layer.pixelFormat = isHdr ? MTLPixelFormatRGBA16Float : MTLPixelFormatBGRA8Unorm;
        ctx->layer.colorspace = isHdr ? ctx->hdrColorSpace : ctx->sdrColorSpace;
    }

    size_t yW = CVPixelBufferGetWidthOfPlane(px, 0);
    size_t yH = CVPixelBufferGetHeightOfPlane(px, 0);
    size_t uvW = CVPixelBufferGetWidthOfPlane(px, 1);
    size_t uvH = CVPixelBufferGetHeightOfPlane(px, 1);
    if (yW == 0 || yH == 0 || uvW == 0 || uvH == 0) return -2;

    CVMetalTextureRef yRef = nullptr, uvRef = nullptr;
    MTLPixelFormat yFmt = is10Bit ? MTLPixelFormatR16Unorm : MTLPixelFormatR8Unorm;
    MTLPixelFormat uvFmt = is10Bit ? MTLPixelFormatRG16Unorm : MTLPixelFormatRG8Unorm;
    if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, ctx->texCache, px, nullptr, yFmt, yW, yH, 0, &yRef) != kCVReturnSuccess) {
        return -3;
    }
    if (CVMetalTextureCacheCreateTextureFromImage(kCFAllocatorDefault, ctx->texCache, px, nullptr, uvFmt, uvW, uvH, 1, &uvRef) != kCVReturnSuccess) {
        CFRelease(yRef);
        return -4;
    }

    id<MTLTexture> texY = CVMetalTextureGetTexture(yRef);
    id<MTLTexture> texUV = CVMetalTextureGetTexture(uvRef);
    id<CAMetalDrawable> drawable = [ctx->layer nextDrawable];
    if (!drawable || !texY || !texUV) {
        CFRelease(yRef);
        CFRelease(uvRef);
        return -5;
    }

    RenderUniforms u{};
    float viewAspect = (float)ctx->width / (float)std::max(1, ctx->height);
    float srcAspect = (src_w > 0 && src_h > 0) ? ((float)src_w / (float)src_h) : (16.0f / 9.0f);
    if (picture_mode == 2) {
        u.scale[0] = 1.0f; u.scale[1] = 1.0f;
    } else if (picture_mode == 1) {
        if (srcAspect > viewAspect) {
            u.scale[0] = srcAspect / viewAspect; u.scale[1] = 1.0f;
        } else {
            u.scale[0] = 1.0f; u.scale[1] = viewAspect / srcAspect;
        }
    } else {
        if (srcAspect > viewAspect) {
            u.scale[0] = 1.0f; u.scale[1] = viewAspect / srcAspect;
        } else {
            u.scale[0] = srcAspect / viewAspect; u.scale[1] = 1.0f;
        }
    }
    fillYuvMatrix(u, colorspace, color_range);
    u.colorTrc = color_trc;
    u.is10Bit = is10Bit ? 1 : 0;
    double maxEdr = 1.0;
    if (ctx->hostView && ctx->hostView.window && ctx->hostView.window.screen) {
        maxEdr = ctx->hostView.window.screen.maximumPotentialExtendedDynamicRangeColorComponentValue;
    }
    u.hdrHeadroom = (float)std::max(1.0, maxEdr);

    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = drawable.texture;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(0.0, 0.0, 0.0, 1.0);

    id<MTLCommandBuffer> cmd = [ctx->queue commandBuffer];
    id<MTLRenderCommandEncoder> enc = [cmd renderCommandEncoderWithDescriptor:pass];
    [enc setRenderPipelineState:(isHdr ? ctx->hdrPipeline : ctx->sdrPipeline)];
    [enc setVertexBytes:&u length:sizeof(u) atIndex:0];
    [enc setFragmentBytes:&u length:sizeof(u) atIndex:0];
    [enc setFragmentTexture:texY atIndex:0];
    [enc setFragmentTexture:texUV atIndex:1];
    [enc drawPrimitives:MTLPrimitiveTypeTriangleStrip vertexStart:0 vertexCount:4];
    [enc endEncoding];

    // Keep source CVPixelBuffer and bound Metal texture wrappers alive until GPU execution finishes
    // so VideoToolbox cannot overwrite or recycle the surface mid-scanout (tearing/jelly fix).
    CVPixelBufferRetain(px);
    [cmd addCompletedHandler:^(id<MTLCommandBuffer> _Nonnull) {
        CFRelease(yRef);
        CFRelease(uvRef);
        CVPixelBufferRelease(px);
    }];

    [cmd presentDrawable:drawable];
    [cmd commit];

    if ((++ctx->frameCounter & 63u) == 0u) {
        CVMetalTextureCacheFlush(ctx->texCache, 0);
    }
    return 0;
}

void orbit_metal_detach(void *raw_ctx) {
    if (!raw_ctx) return;
    OrbitMetalContext *ctx = static_cast<OrbitMetalContext *>(raw_ctx);
    if (ctx->layer) {
        [ctx->layer removeFromSuperlayer];
        ctx->layer = nil;
    }
    if (ctx->texCache) {
        CFRelease(ctx->texCache);
        ctx->texCache = nullptr;
    }
    if (ctx->sdrColorSpace) {
        CGColorSpaceRelease(ctx->sdrColorSpace);
        ctx->sdrColorSpace = nullptr;
    }
    if (ctx->hdrColorSpace) {
        CGColorSpaceRelease(ctx->hdrColorSpace);
        ctx->hdrColorSpace = nullptr;
    }
    delete ctx;
}

}
