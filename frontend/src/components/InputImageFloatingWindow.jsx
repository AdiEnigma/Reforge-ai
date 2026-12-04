import React, { useState, useRef, useEffect, useMemo } from 'react';

const Icon = ({ children, className = '' }) => (
  <span className={`icon material-symbols-outlined ${className}`} aria-hidden="true">{children}</span>
);

export function resolveInputImageUrl(image) {
  if (!image) return '';
  if (typeof image === 'string') return image;
  if (typeof image.url === 'string' && image.url.trim()) return image.url;
  if (typeof image.previewUrl === 'string' && image.previewUrl.trim()) return image.previewUrl;
  if (typeof image.src === 'string' && image.src.trim()) return image.src;
  if (typeof image.dataUrl === 'string' && image.dataUrl.trim()) return image.dataUrl;
  if (typeof image.data === 'string' && image.data.trim()) {
    if (image.data.startsWith('data:')) return image.data;
    const mime = image.mimeType || 'image/jpeg';
    return `data:${mime};base64,${image.data}`;
  }
  return '';
}

const DEFAULT_POS = { x: 12, y: 40 };
const DEFAULT_SIZE = { width: 220, height: 176 };
const MIN_WIDTH = 152;
const MIN_HEIGHT = 120;

export function InputImageFloatingWindow({
  images = [],
  componentId = '',
  componentName = '',
  containerRef = null,
}) {
  const rawImages = Array.isArray(images) ? images : [];
  const validImages = useMemo(() => {
    return rawImages
      .map((img, idx) => ({
        id: img?.id || `input-img-${idx}`,
        name: img?.name || `View ${idx + 1}`,
        viewAngle: img?.viewAngle || '',
        src: resolveInputImageUrl(img),
      }))
      .filter((item) => Boolean(item.src));
  }, [rawImages]);

  const [currentIndex, setCurrentIndex] = useState(0);
  const [isMinimized, setIsMinimized] = useState(false);
  const [pos, setPos] = useState(DEFAULT_POS);
  const [size, setSize] = useState(DEFAULT_SIZE);
  const [failedSrcs, setFailedSrcs] = useState(() => new Set());

  const dragRef = useRef({ active: false, startX: 0, startY: 0, origX: 0, origY: 0 });
  const resizeRef = useRef({ active: false, startX: 0, startY: 0, origW: 0, origH: 0 });

  // Reset image index and error state when switching components.
  useEffect(() => {
    setCurrentIndex(0);
    setFailedSrcs(new Set());
  }, [componentId]);

  // Clamp index if images are removed.
  useEffect(() => {
    if (validImages.length === 0) {
      setCurrentIndex(0);
    } else if (currentIndex >= validImages.length) {
      setCurrentIndex(validImages.length - 1);
    }
  }, [validImages.length, currentIndex]);

  const getBounds = () => {
    const el = containerRef?.current;
    if (!el) {
      return { width: 800, height: 500 };
    }
    const rect = el.getBoundingClientRect();
    return {
      width: Math.max(MIN_WIDTH + 16, rect.width),
      height: Math.max(MIN_HEIGHT + 16, rect.height),
    };
  };

  // Keep the floating window inside the workspace when the workspace itself resizes.
  useEffect(() => {
    const el = containerRef?.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const clampToWorkspace = () => {
      const bounds = getBounds();
      const activeWidth = isMinimized ? Math.min(size.width, 190) : size.width;
      const activeHeight = isMinimized ? 30 : size.height;
      setSize((prev) => ({
        width: Math.max(MIN_WIDTH, Math.min(prev.width, bounds.width - 12)),
        height: Math.max(MIN_HEIGHT, Math.min(prev.height, bounds.height - 12)),
      }));
      setPos((prev) => ({
        x: Math.max(4, Math.min(prev.x, bounds.width - activeWidth - 4)),
        y: Math.max(4, Math.min(prev.y, bounds.height - activeHeight - 4)),
      }));
    };
    const observer = new ResizeObserver(clampToWorkspace);
    observer.observe(el);
    return () => observer.disconnect();
  }, [containerRef, isMinimized, size.width, size.height]);

  if (rawImages.length === 0) {
    return null;
  }

  const hasValidImages = validImages.length > 0;
  const safeIndex = hasValidImages ? Math.max(0, Math.min(currentIndex, validImages.length - 1)) : 0;
  const activeImage = hasValidImages ? validImages[safeIndex] : null;
  const hasMultiple = validImages.length > 1;
  const isImageBroken = !activeImage || failedSrcs.has(activeImage.src);

  const stopCanvasInteraction = (e) => {
    e.stopPropagation();
  };

  const handleDragStart = (e) => {
    if (e.target.closest('button')) return;
    e.preventDefault();
    e.stopPropagation();

    const bounds = getBounds();
    const activeWidth = isMinimized ? Math.min(size.width, 190) : size.width;
    const activeHeight = isMinimized ? 30 : size.height;

    dragRef.current = {
      active: true,
      startX: e.clientX,
      startY: e.clientY,
      origX: pos.x,
      origY: pos.y,
    };
    document.body.style.userSelect = 'none';
    document.body.style.cursor = 'move';

    const onMove = (moveEv) => {
      if (!dragRef.current.active) return;
      const dx = moveEv.clientX - dragRef.current.startX;
      const dy = moveEv.clientY - dragRef.current.startY;
      const maxX = Math.max(4, bounds.width - activeWidth - 4);
      const maxY = Math.max(4, bounds.height - activeHeight - 4);
      setPos({
        x: Math.max(4, Math.min(maxX, dragRef.current.origX + dx)),
        y: Math.max(4, Math.min(maxY, dragRef.current.origY + dy)),
      });
    };

    const onUp = () => {
      dragRef.current.active = false;
      document.body.style.userSelect = '';
      document.body.style.cursor = '';
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };

    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const handleResizeStart = (e) => {
    if (isMinimized) return;
    e.preventDefault();
    e.stopPropagation();

    const bounds = getBounds();
    resizeRef.current = {
      active: true,
      startX: e.clientX,
      startY: e.clientY,
      origW: size.width,
      origH: size.height,
    };
    document.body.style.userSelect = 'none';
    document.body.style.cursor = 'nwse-resize';

    const onMove = (moveEv) => {
      if (!resizeRef.current.active) return;
      const dx = moveEv.clientX - resizeRef.current.startX;
      const dy = moveEv.clientY - resizeRef.current.startY;
      const maxW = Math.max(MIN_WIDTH, bounds.width - pos.x - 6);
      const maxH = Math.max(MIN_HEIGHT, bounds.height - pos.y - 6);
      setSize({
        width: Math.max(MIN_WIDTH, Math.min(maxW, resizeRef.current.origW + dx)),
        height: Math.max(MIN_HEIGHT, Math.min(maxH, resizeRef.current.origH + dy)),
      });
    };

    const onUp = () => {
      resizeRef.current.active = false;
      document.body.style.userSelect = '';
      document.body.style.cursor = '';
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };

    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const handlePrev = (e) => {
    e.stopPropagation();
    setCurrentIndex((prev) => (prev - 1 + validImages.length) % validImages.length);
  };

  const handleNext = (e) => {
    e.stopPropagation();
    setCurrentIndex((prev) => (prev + 1) % validImages.length);
  };

  return (
    <div
      className={`input-ref-window ${isMinimized ? 'minimized' : ''}`}
      style={{
        left: `${pos.x}px`,
        top: `${pos.y}px`,
        width: isMinimized ? `${Math.min(size.width, 200)}px` : `${size.width}px`,
        height: isMinimized ? 'auto' : `${size.height}px`,
      }}
      role="region"
      aria-label="Input reconstruction image"
      onPointerDown={stopCanvasInteraction}
      onMouseDown={stopCanvasInteraction}
      onWheel={stopCanvasInteraction}
    >
      <div
        className="input-ref-header"
        onMouseDown={handleDragStart}
        title="Drag to move window around workspace"
      >
        <div className="input-ref-title-group">
          <Icon className="input-ref-icon">photo_camera</Icon>
          <span className="input-ref-title">
            {componentName ? `${componentName}` : 'INPUT IMAGE'}
          </span>
          {hasMultiple && (
            <span className="input-ref-counter">
              {safeIndex + 1}/{validImages.length}
            </span>
          )}
        </div>

        <button
          type="button"
          className="input-ref-min-btn"
          onClick={(e) => {
            e.stopPropagation();
            setIsMinimized((prev) => !prev);
          }}
          title={isMinimized ? 'Restore input image window' : 'Minimize input image window'}
          aria-label={isMinimized ? 'Restore input image window' : 'Minimize input image window'}
        >
          <Icon>{isMinimized ? 'open_in_full' : 'remove'}</Icon>
        </button>
      </div>

      {!isMinimized && (
        <div className="input-ref-body">
          {isImageBroken ? (
            <div className="input-ref-unavailable">
              <Icon>broken_image</Icon>
              <span>Image preview unavailable — re-upload in Components tab.</span>
            </div>
          ) : (
            <img
              src={activeImage.src}
              alt={activeImage.name || `Input image ${safeIndex + 1}`}
              className="input-ref-img"
              draggable={false}
              onError={() => {
                if (activeImage?.src) {
                  setFailedSrcs((prev) => {
                    const next = new Set(prev);
                    next.add(activeImage.src);
                    return next;
                  });
                }
              }}
            />
          )}

          {hasMultiple && (
            <>
              <button
                type="button"
                className="input-ref-nav-btn prev"
                onClick={handlePrev}
                title="Previous image"
                aria-label="Previous input image"
              >
                <Icon>chevron_left</Icon>
              </button>
              <button
                type="button"
                className="input-ref-nav-btn next"
                onClick={handleNext}
                title="Next image"
                aria-label="Next input image"
              >
                <Icon>chevron_right</Icon>
              </button>
            </>
          )}

          {activeImage?.viewAngle && (
            <span className="input-ref-caption">{activeImage.viewAngle}</span>
          )}

          <div
            className="input-ref-resize-handle"
            onMouseDown={handleResizeStart}
            title="Drag corner to resize"
            aria-label="Resize input image window"
          >
            <Icon>signal_cellular_0_bar</Icon>
          </div>
        </div>
      )}
    </div>
  );
}

export default InputImageFloatingWindow;
